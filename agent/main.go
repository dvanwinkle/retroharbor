package main

import (
	"bufio"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"log"
	"maps"
	random "math/rand/v2"
	"os"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

// Scheme "ed25519" means Token and Next are signing seeds. Empty means legacy bearer tokens.
// Trust "pin" means the server presents its own identity and only the pin is checked.
type identity struct{ Token, Next, Pin, ID, Destination, Scheme, Trust string }
type heartbeat struct {
	ID, State         string
	Revision, Applied int64
	// The owner's request to delete removed games, or 0.
	Cleanup int64
}
type agent struct {
	media, bios *os.Root
	allow       map[string]string
	knownBios   map[string]map[string]bool
	rate        int64
	pause       bool
	autoFill    bool
	fillTries   int       // remaining retries for details and covers after a sync
	nextRefill  time.Time // when to consider filling them without a sync
	cache       *cache    // only during a sync or a fill that follows one
	hashed      int64     // bytes read to check files
	indexMisses int       // polls in a row the game list could not be read after a sync
	removed     *uint64   // bytes of removed games on the card, once measured
	measured    time.Time
	*connection
	state       string
	roms        *os.Root
	saves       *os.Root
	nativeSaves []saveBinding
	identity    identity
	adapter     frontend
}

func randomKey() string { var b [32]byte; cryptoRead(b[:]); return hex.EncodeToString(b[:]) }
func cryptoRead(b []byte) {
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
}
func save(path string, value any) error {
	raw, err := json.Marshal(value)
	if err != nil {
		return err
	}
	file, err := os.CreateTemp(filepath.Dir(path), ".pending-*")
	if err != nil {
		return err
	}
	defer os.Remove(file.Name())
	if _, err = file.Write(raw); err == nil {
		err = file.Sync()
	}
	cerr := file.Close()
	if err != nil {
		return err
	}
	if cerr != nil {
		return cerr
	}
	return os.Rename(file.Name(), path)
}
func (a *agent) useCredential(secret string) {
	a.token, a.signing, a.device = secret, a.identity.Scheme == "ed25519", a.identity.ID
}
func (a *agent) persist() error { return save(filepath.Join(a.state, "identity.json"), a.identity) }
func (a *agent) ping(more ...map[string]any) (heartbeat, error) {
	var disk syscall.Statfs_t
	if err := syscall.Statfs(a.roms.Name(), &disk); err != nil {
		return heartbeat{}, err
	}
	var h heartbeat
	body := map[string]any{"version": version, "free": uint64(disk.Bavail) * uint64(disk.Bsize), "total": uint64(disk.Blocks) * uint64(disk.Bsize)}
	a.measure(time.Now())
	if a.removed != nil {
		body["removed"] = *a.removed
	}
	for _, m := range more {
		maps.Copy(body, m)
	}
	err := a.call("heartbeat", body, &h)
	if err == nil && a.identity.ID != "" && h.ID != a.identity.ID {
		err = errors.New("wrong device identity")
	}
	return h, err
}
func (a *agent) rotate() error {
	if a.identity.Next == "" {
		a.identity.Next = randomKey()
		if err := a.persist(); err != nil {
			return err
		}
	}
	a.useCredential(a.identity.Next)
	if _, err := a.ping(); err != nil {
		a.useCredential(a.identity.Token)
		if !errors.Is(err, statusError(401)) {
			return err
		}
		next := map[string]string{"token": a.identity.Next}
		if a.signing {
			next = map[string]string{"key": publicKey(a.identity.Next)}
		}
		if err = a.call("rotate", next, &struct{}{}); err != nil {
			return err
		}
	}
	a.identity.Token = a.identity.Next
	a.useCredential(a.identity.Next)
	a.identity.Next = ""
	return a.persist()
}
func (a *agent) report(revision int64, status string, detail ...string) error {
	body := map[string]any{"revision": revision, "status": status}
	if len(detail) > 0 {
		body["detail"] = detail[0]
	}
	return a.call("report", body, &struct{}{})
}
func (a *agent) applied(revision int64, skipped skips) error {
	body := map[string]any{"revision": revision, "status": "applied"}
	if len(skipped) > 0 {
		body["skipped"] = skipped.list()
	}
	return a.call("report", body, &struct{}{})
}
func (a *agent) tick() error {
	if a.identity.Next != "" {
		if err := a.rotate(); err != nil {
			return err
		}
	}
	h, err := a.ping()
	if err != nil {
		return err
	}
	if a.identity.ID == "" {
		a.identity.ID = h.ID
		if err = a.persist(); err != nil {
			return err
		}
	}
	if h.State != "approved" {
		log.Print("Awaiting approval for ", h.ID)
		return nil
	}
	// Tell the owner why a waiting sync could not even begin.
	stopped := func(err error) error {
		if h.Revision != h.Applied && !errors.Is(err, errBusy) {
			_ = a.report(h.Revision, "failed", err.Error())
		}
		return err
	}
	if err = a.refreshPolicy(); err != nil {
		return stopped(err)
	}
	if a.saves != nil {
		if err = a.restore(); err != nil {
			return stopped(err)
		}
	}
	if a.pause {
		return nil
	}
	if h.Cleanup > 0 {
		// Before the sync, which may need the room.
		if err = a.free(h.Cleanup); err != nil && !errors.Is(err, errBusy) {
			return err
		}
	}
	if h.Revision == 0 || h.Revision == h.Applied {
		if a.fillTries == 0 && a.refillDue(time.Now()) {
			a.fillTries = fillRetries
		}
		if a.fillTries > 0 {
			a.fill()
		}
		return nil
	}
	var m manifest
	if err = a.call("manifest", nil, &m); err != nil {
		return stopped(err)
	}
	report := func(status string, detail ...string) error {
		return a.report(m.Revision, status, detail...)
	}
	if err = report("downloading"); err != nil {
		return err
	}
	skipped, err := a.reconcile(m)
	if err != nil {
		// The game list cannot be read while the frontend rebuilds it.
		if errors.Is(err, errIndex) && a.indexMisses < indexPatience {
			a.indexMisses++
			err = errIndexPending
		}
		if errors.Is(err, errBusy) || errors.Is(err, errIndexPending) {
			return report("deferred")
		}
		a.indexMisses = 0
		_ = report("failed", err.Error())
		return err
	}
	a.indexMisses = 0
	if len(skipped) > 0 {
		log.Print(skipped)
		// "Applied" would claim the skipped games too if the server cannot
		// tell them apart, as with an older one or an oversized list.
		if !m.Skips || len(skipped) > skipLimit {
			_ = report("failed", skipped.Error())
			return skipped
		}
	}
	if _, ok := a.adapter.(knulli); ok && a.autoFill {
		a.fillTries = fillRetries
		// The frontend rebuilds its game lists after answering the reload.
		time.Sleep(settle)
		a.fill()
	}
	return a.applied(m.Revision, skipped)
}

const fillRetries = 5

// Polls to wait for a readable game list before calling the sync failed.
const indexPatience = 3

var settle = 5 * time.Second

// Details and covers are extras: a failure is logged, never a failed sync,
// and retried on later polls.
func (a *agent) fill() {
	k := a.adapter.(knulli)
	a.fillTries--
	a.openCache()
	defer a.closeCache()
	n, err := a.fillMetadata(k)
	if err != nil {
		log.Print("Could not fill game details: ", err)
	} else if n > 0 {
		log.Printf("Filled missing details for %d games", n)
	}
	n, artErr := a.fillArtwork(k)
	if artErr != nil {
		log.Print("Could not add covers: ", artErr)
	} else if n > 0 {
		log.Printf("Added covers for %d games", n)
	}
	if err == nil && artErr == nil {
		a.fillTries = 0
		a.cache.Filled, a.cache.dirty = time.Now().Unix(), true
	}
}

// version is set at release build time with -ldflags.
var version = "dev"

func main() {
	origins := flag.String("servers", "", "comma-separated trusted HTTPS origins")
	pin := flag.String("pin", "", "trusted TLS public key digest")
	serverIdentity := flag.Bool("server-identity", false, "with -pair, trust the server's own key by pin alone, without a certificate authority")
	state := flag.String("state", "", "private persistent state directory")
	roms := flag.String("roms", "", "ROM destination")
	name := flag.String("pair", "", "device name, read single-use code from stdin")
	rotate := flag.Bool("rotate", false, "rotate device token")
	once := flag.Bool("once", false, "one reconciliation")
	savePath := flag.String("saves", "", "optional mirrored save directory")
	checkSaves := flag.Bool("check-native-saves", false, "check selected KNULLI save mappings offline without backing up")
	var bindings []saveBinding
	flag.Func("native-save", "explicit KNULLI backup mapping GAME_ID=filename.srm (repeatable)", func(value string) error {
		binding, err := parseSaveBinding(value)
		if err == nil {
			bindings = append(bindings, binding)
		}
		return err
	})
	media := flag.String("media", "", "optional immutable metadata and artwork directory")
	bios := flag.String("bios", "", "optional firmware directory")
	approved := flag.String("allowlist", "", "local platform/filename to SHA-256 JSON file")
	rate := flag.Int64("game-rate", 0, "game bytes per second, zero means unlimited")
	pause := flag.Bool("pause-games", false, "continue saves and heartbeats only")
	mode := flag.String("adapter", "sim", "sim, desktop, knulli or batocera")
	simulate := flag.String("simulate-play", "", "offline simulator game ID")
	seconds := flag.Int("seconds", 1, "simulated play duration")
	diagnose := flag.Bool("probe", false, "read-only KNULLI compatibility report")
	checkState := flag.Bool("check-state", false, "check an existing state directory without pairing or writing")
	menu := flag.Bool("check-menu", false, "check assigned game hashes and KNULLI menu index without syncing")
	inspect := flag.Bool("check-install", false, "inspect an approved assignment against a fresh KNULLI ROM destination without syncing")
	confirm := flag.Bool("confirm-original-root", false, "bind a legacy identity to its verified original ROM directory and adapter, then exit")
	preview := flag.Bool("check-metadata", false, "preview native metadata fills without writing")
	art := flag.Bool("check-artwork", false, "compare verified PNG assignments with KNULLI images without changing them")
	fill := flag.Bool("fill-metadata", false, "fill missing KNULLI description, developer, publisher, genre and cover once")
	autoFill := flag.Bool("fill-after-sync", false, "fill missing KNULLI game details after each applied revision")
	playing := flag.Bool("check-playing", false, "verify a running managed KNULLI game and preview cached rules offline")
	track := flag.Bool("track-play", false, "record one active KNULLI session locally until exit or game change")
	replacement := flag.String("replace-pin", "", "verified new proxy public key digest. Requires the old -pin")
	recoverRevision := flag.Int64("recover-inventory", 0, "explicitly reclaim verified KNULLI folders for the specified assignment revision")
	storageTest := flag.String("test-persistence", "", "Linux state reboot test. Use start or the printed verification code")
	flag.Parse()
	if len(bindings) > 0 && (*mode != "knulli" || *savePath == "" || !directory(strings.TrimRight(*savePath, "/"))) {
		log.Fatal("native save mappings require -adapter knulli and an existing unlinked -saves directory")
	}
	if *checkSaves {
		if len(bindings) == 0 {
			log.Fatal("specify at least one -native-save mapping")
		}
		flag.Visit(func(f *flag.Flag) {
			switch f.Name {
			case "adapter", "roms", "state", "saves", "native-save", "check-native-saves":
			default:
				log.Fatal("run -check-native-saves separately without a server")
			}
		})
	}
	persistenceRequested := false
	flag.Visit(func(f *flag.Flag) {
		if f.Name == "test-persistence" {
			persistenceRequested = true
		}
	})
	if persistenceRequested {
		flag.Visit(func(other *flag.Flag) {
			if other.Name != "state" && other.Name != "test-persistence" {
				log.Fatal("run -test-persistence separately with only -state")
			}
		})
		boot, err := os.ReadFile("/proc/sys/kernel/random/boot_id")
		if err != nil {
			log.Fatal("Linux boot identifier unavailable")
		}
		result, err := testPersistence(*state, *storageTest, strings.TrimSpace(string(boot)))
		if err != nil {
			log.Fatal(err)
		}
		fmt.Println(result)
		return
	}
	recovering := false
	replacing := false
	flag.Visit(func(f *flag.Flag) {
		if f.Name == "recover-inventory" {
			recovering = true
		}
		if f.Name == "replace-pin" {
			replacing = true
		}
	})
	if recovering {
		if *recoverRevision <= 0 || *mode != "knulli" {
			log.Fatal("provide a positive recovery revision and -adapter knulli")
		}
		flag.Visit(func(f *flag.Flag) {
			switch f.Name {
			case "recover-inventory", "adapter", "state", "roms", "servers", "pin":
			default:
				log.Fatal("run inventory recovery separately")
			}
		})
	}
	if *preview {
		flag.Visit(func(f *flag.Flag) {
			switch f.Name {
			case "check-metadata", "state", "roms", "servers", "pin", "adapter":
			default:
				log.Fatal("run -check-metadata separately")
			}
		})
	}
	if replacing && (*pin == "" || *replacement == "" || *track || *playing || *fill || *art || *menu || *inspect || *confirm || *diagnose || *checkState || *simulate != "" || *name != "" || *rotate || *savePath != "" || *media != "" || *bios != "" || *pause || *once) {
		log.Fatal("run -replace-pin separately with the original -pin")
	}
	if *track && *playing {
		log.Fatal("choose one play operation")
	}
	if (*playing || *track) && (*mode != "knulli" || *fill || *art || *menu || *inspect || *confirm || *diagnose || *checkState || *simulate != "" || *name != "" || *rotate || *savePath != "" || *media != "" || *bios != "" || *pause) {
		log.Fatal("run the play operation separately with -adapter knulli")
	}
	if *fill && (*art || *mode != "knulli" || *menu || *inspect || *confirm || *diagnose || *checkState || *simulate != "" || *name != "" || *rotate || *savePath != "" || *media != "" || *bios != "" || *pause) {
		log.Fatal("run -fill-metadata separately with -adapter knulli")
	}
	if (*menu && *inspect) || (*art && (*menu || *inspect)) {
		log.Fatal("choose one inspection mode")
	}
	inspecting := *inspect || *menu || *art || *preview
	if *confirm && (inspecting || *diagnose || *checkState || *simulate != "" || *name != "" || *rotate) {
		log.Fatal("run -confirm-original-root separately")
	}
	if inspecting && (*diagnose || *checkState || *simulate != "" || *name != "" || *rotate || *savePath != "" || *media != "" || *bios != "") {
		log.Fatal("run inspection separately from other operations")
	}
	if *checkState {
		if err := checkStateDirectory(*state); err != nil {
			log.Fatal(err)
		}
		fmt.Println("State directory owner and permissions passed. Persistence and network sharing remain unverified.")
		return
	}
	if *diagnose {
		if err := json.NewEncoder(os.Stdout).Encode(probe(knulli{}, *state)); err != nil {
			log.Fatal("cannot write report")
		}
		return
	}
	if *state == "" || *roms == "" {
		log.Fatal("set -state and -roms")
	}
	if !*checkSaves && !recovering && !replacing && !inspecting && !*confirm && !*fill && !*playing && !*track {
		if err := os.MkdirAll(*state, 0700); err != nil {
			log.Fatal(err)
		}
	} else if !directory(strings.TrimRight(*roms, "/")) {
		log.Fatal("provide an existing ROM directory without a final symlink")
	}
	if err := checkStateDirectory(*state); err != nil {
		log.Fatal(err)
	}
	lock, err := os.Open(*state)
	if err != nil {
		log.Fatal(err)
	}
	defer lock.Close()
	if syscall.Flock(int(lock.Fd()), syscall.LOCK_EX|syscall.LOCK_NB) != nil {
		log.Fatal("state already in use")
	}
	root, err := os.OpenRoot(*roms)
	if err != nil {
		log.Fatal(err)
	}
	defer root.Close()
	a := agent{state: *state, roms: root, adapter: simulator{*state}}
	a.nativeSaves = bindings
	a.rate = *rate
	a.pause = *pause
	if *autoFill && *mode != "knulli" {
		log.Fatal("-fill-after-sync needs -adapter knulli")
	}
	a.autoFill = *autoFill
	if *rate < 0 || (*rate > 0 && *rate < 1024) {
		log.Fatal("rate must be zero or at least 1024")
	}
	if *media != "" {
		a.media, err = os.OpenRoot(*media)
		if err != nil {
			log.Fatal(err)
		}
		defer a.media.Close()
	}
	if *bios != "" {
		if *mode == "knulli" && *approved == "" {
			list, readErr := os.ReadFile(knulliBiosList)
			if a.knownBios = knownBios(list); readErr != nil || len(a.knownBios) == 0 {
				log.Fatal("KNULLI's BIOS list is missing or unreadable")
			}
		} else if raw, readErr := os.ReadFile(*approved); readErr != nil || json.Unmarshal(raw, &a.allow) != nil {
			log.Fatal("provide trusted local firmware allowlist")
		}
		a.bios, err = os.OpenRoot(*bios)
		if err != nil {
			log.Fatal(err)
		}
		defer a.bios.Close()
	}
	if *savePath != "" {
		a.saves, err = os.OpenRoot(*savePath)
		if err != nil {
			log.Fatal(err)
		}
		defer a.saves.Close()
	}
	if *mode == "desktop" {
		a.adapter = desktop{*state}
	} else if *mode == "knulli" || *mode == "batocera" {
		a.adapter = knulli{}
	} else if *mode != "sim" {
		log.Fatal("unsupported adapter")
	}
	data, err := os.ReadFile(filepath.Join(*state, "identity.json"))
	if err == nil {
		if json.Unmarshal(data, &a.identity) != nil || a.identity.Token == "" {
			log.Fatal("invalid identity")
		}
		if *pin != "" && *pin != a.identity.Pin {
			log.Fatal("unexpected server key change")
		}
		*pin = a.identity.Pin
	} else if !errors.Is(err, os.ErrNotExist) {
		log.Fatal(err)
	}
	if *simulate != "" {
		if *mode != "sim" {
			log.Fatal("play simulation only")
		}
		if err = a.simulate(*simulate, *seconds); err != nil {
			log.Fatal(err)
		}
		return
	}
	if !inspecting {
		if err = a.bindDestination(*mode, *confirm); err != nil {
			log.Fatal(err)
		}
		if *confirm {
			fmt.Println("Original ROM directory and adapter bound locally")
			return
		}
	}
	if *checkSaves {
		if a.identity.ID == "" {
			log.Fatal("use a paired native installation")
		}
		report, err := a.checkNativeSaves()
		if err != nil {
			log.Fatal("cannot verify native saves. Check the idle frontend, managed files and save mappings")
		}
		if json.NewEncoder(os.Stdout).Encode(report) != nil {
			log.Fatal("cannot write native save report")
		}
		if report.Ready != report.Selected {
			os.Exit(1)
		}
		return
	}
	if replacing {
		if err := a.replacePin(strings.Split(*origins, ","), *pin, *replacement, nil); err != nil {
			log.Fatal(err)
		}
		fmt.Println("Proxy key updated. Restart normal sync without pin flags.")
		return
	}
	if *playing || *track {
		if a.identity.ID == "" {
			log.Fatal("use a paired native installation")
		}
		if *track {
			seconds, err := a.trackPlay(knulli{}, time.Now, time.Sleep)
			fmt.Printf("Recorded %d seconds locally. No play limits enforced.\n", seconds)
			if err != nil {
				log.Fatal(err)
			}
			return
		}
		report, err := a.checkPlaying(knulli{}, time.Now)
		if err != nil {
			log.Fatal(err)
		}
		if json.NewEncoder(os.Stdout).Encode(report) != nil {
			log.Fatal("cannot write play report")
		}
		return
	}
	if *serverIdentity && (*name == "" || a.identity.ID != "") {
		log.Fatal("use -server-identity only when pairing")
	}
	a.connection, err = connect(strings.Split(*origins, ","), *pin, nil, *serverIdentity || a.identity.Trust == "pin")
	if err != nil {
		log.Fatal(err)
	}
	if inspecting || *fill || recovering {
		if a.identity.ID == "" || a.identity.Next != "" {
			log.Fatal("use an enrolled device with no pending rotation")
		}
		a.useCredential(a.identity.Token)
		if recovering {
			count, err := a.recoverInventory(*recoverRevision)
			if err != nil {
				log.Fatal(err)
			}
			fmt.Printf("Recovered %d verified game folders. Run normal sync to verify the menu.\n", count)
			return
		}
		if *fill {
			n, err := a.fillMetadata(knulli{})
			fmt.Printf("Verified metadata updates: %d\n", n)
			if err != nil {
				log.Fatal(err)
			}
			n, err = a.fillArtwork(knulli{})
			fmt.Printf("Verified cover updates: %d\n", n)
			if err != nil {
				log.Fatal(err)
			}
			return
		}
		if *preview {
			report, err := a.checkMetadata(knulli{})
			if err != nil {
				log.Fatal(err)
			}
			if json.NewEncoder(os.Stdout).Encode(report) != nil {
				log.Fatal("cannot write metadata report")
			}
			return
		}
		if *art {
			report, err := a.checkArtwork(knulli{})
			if err != nil {
				log.Fatal(err)
			}
			if json.NewEncoder(os.Stdout).Encode(report) != nil {
				log.Fatal("cannot write artwork report")
			}
			return
		}
		if *menu {
			report, err := a.checkMenu(knulli{})
			if err != nil {
				log.Fatal(err)
			}
			if json.NewEncoder(os.Stdout).Encode(report) != nil {
				log.Fatal("cannot write menu report")
			}
			if !report.Passed {
				os.Exit(1)
			}
			return
		}
		report, err := a.inspectInstall(knulli{})
		if err != nil {
			log.Fatal(err)
		}
		if err = json.NewEncoder(os.Stdout).Encode(report); err != nil {
			log.Fatal("cannot write installation report")
		}
		if !report.Passed {
			os.Exit(1)
		}
		return
	}
	if *name != "" {
		if a.identity.ID != "" {
			log.Fatal("already enrolled")
		}
		if a.identity.Token == "" || a.identity.Scheme == "" {
			// New and unfinished pairings always use a signing key.
			a.identity.Token, a.identity.Pin, a.identity.Scheme = randomKey(), *pin, "ed25519"
			if *serverIdentity {
				a.identity.Trust = "pin"
			}
			if err = a.persist(); err != nil {
				log.Fatal(err)
			}
		}
		fmt.Fprintln(os.Stderr, "Enter pairing code:")
		reader := bufio.NewScanner(os.Stdin)
		if !reader.Scan() {
			log.Fatal("missing code")
		}
		var enrolled struct{ ID string }
		err = a.call("enroll", map[string]string{"code": reader.Text(), "key": publicKey(a.identity.Token), "name": *name}, &enrolled)
		if err != nil {
			log.Fatal(err)
		}
		a.identity.ID = enrolled.ID
		if err = a.persist(); err != nil {
			log.Fatal(err)
		}
		log.Print("Approve device ", enrolled.ID)
	}
	a.useCredential(a.identity.Token)
	if a.token == "" {
		log.Fatal("pair first")
	}
	if *rotate {
		if err = a.rotate(); err != nil {
			log.Fatal(err)
		}
		return
	}
	delay := 5
	for {
		var backupErr error
		if a.saves != nil && a.adapter.idle() == nil {
			backupErr = a.backup()
		}
		err = a.tick()
		err = errors.Join(err, backupErr)
		if err != nil {
			log.Print(err)
			delay = min(delay*2, 300)
		} else {
			delay = 15
		}
		if *once {
			if err != nil {
				os.Exit(1)
			}
			return
		}
		time.Sleep(time.Duration(delay+random.IntN(5)) * time.Second)
	}
}

func (a *agent) reconcile(m manifest) (skips, error) {
	done := make(chan struct{})
	finished := make(chan struct{})
	go func() {
		defer close(finished)
		ticker := time.NewTicker(20 * time.Second)
		defer ticker.Stop()
		for {
			select {
			case <-done:
				return
			case <-ticker.C:
				if _, err := a.ping(); err != nil {
					log.Print(err)
				}
				if a.saves != nil && a.adapter.idle() == nil {
					if err := a.backup(); err != nil {
						log.Print(err)
					}
				}
			}
		}
	}()
	skipped, err := a.apply(m)
	close(done)
	<-finished
	return skipped, err
}

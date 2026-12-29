package integration

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

var ErrConflict = errors.New("configuration conflict")

type Result struct{ Status, Message string }
type operation struct {
	id                     string
	config, state, journal store.File
	settings, previous     obj
}
type plan struct {
	data   []byte
	next   obj
	detail string
	skip   bool
}

func (o *operation) conflict(field string) error {
	return fmt.Errorf("%w: %s changed outside LLM HUD in %s; kept configuration and recovery record", ErrConflict, field, o.config.Path)
}

func readRecord(f store.File) (obj, error) {
	if !f.Exists {
		return nil, nil
	}
	return values.Decode(f.Data)
}
func validate(id string, record obj, target string) error {
	if record == nil {
		return nil
	}
	version, _ := values.Int(record["schema"])
	if version != 1 && !(id == "claude" && version == 2) {
		return fmt.Errorf("unsupported %s recovery schema %d; kept state", id, version)
	}
	field := "config_path"
	if id == "claude" || id == "agy" {
		field = "settings_path"
	}
	path := values.Text(record[field])
	if path == "" || filepath.Clean(path) != target {
		return fmt.Errorf("%s recovery record targets a different file", id)
	}
	valid := false
	switch id {
	case "claude", "agy":
		valid = validCommandRecord(id, record)
	case "kiro":
		valid = validKiroRecord(record)
	case "codex":
		valid = validCodexRecord(record)
	case "codex-footer":
		valid = validFooterRecord(record)
	}
	if !valid {
		return fmt.Errorf("invalid %s recovery record", id)
	}
	return nil
}
func readState(id, target string) (store.File, obj, error) {
	f, err := store.Read(records(id, ".json"), true)
	if err != nil {
		return f, nil, err
	}
	record, err := readRecord(f)
	if err != nil {
		return f, nil, err
	}
	return f, record, validate(id, record, target)
}
func load(id string, recoverJournal bool) (*operation, error) {
	o := &operation{id: id}
	var err error
	o.config, err = store.Read(configPath(id), false)
	if err != nil {
		return nil, err
	}
	o.settings = obj{}
	if o.config.Exists {
		if clientID(id) == "codex" {
			o.settings, err = parseTOML(o.config.Data)
		} else {
			o.settings, err = values.Decode(o.config.Data)
		}
		if err != nil {
			return nil, fmt.Errorf("cannot read %s: %w", o.config.Path, err)
		}
	}
	o.state, o.previous, err = readState(id, o.config.Target)
	if err != nil {
		return nil, err
	}
	o.journal, err = store.Read(records(id, ".journal.json"), true)
	if err != nil {
		return nil, err
	}
	if clientID(id) == "codex" {
		other := "codex-footer"
		if id == "codex-footer" {
			other = "codex"
		}
		if _, e := os.Lstat(records(other, ".journal.json")); !os.IsNotExist(e) {
			return nil, fmt.Errorf("pending %s transaction; recover that operation first", other)
		}
		_, record, e := readState(other, o.config.Target)
		if e != nil {
			return nil, e
		}
		if other == "codex-footer" && record != nil && !matchFooter(o.settings, record, false) {
			return nil, o.conflict("Codex footer")
		}
	}
	if o.journal.Exists {
		if !recoverJournal {
			return nil, fmt.Errorf("pending transaction for %s; retry the interrupted operation", id)
		}
		if err = o.recover(); err != nil {
			return nil, err
		}
		return load(id, false)
	}
	return o, nil
}

func (o *operation) matches(record obj, original bool) bool {
	if record == nil {
		return false
	}
	switch o.id {
	case "claude", "agy":
		return matchCommand(o.id, o.settings, record, original)
	case "kiro":
		return matchKiro(o.settings, record, original)
	case "codex":
		return matchCodex(o.settings, record, original)
	case "codex-footer":
		return matchFooter(o.settings, record, original)
	}
	return false
}

func writeRecord(f store.File, m obj) error {
	if m == nil {
		return f.Remove()
	}
	data, err := store.JSON(m)
	if err != nil {
		return err
	}
	return f.Write(data)
}

// A journal may have been written by 1.x. Resolve it against the managed
// fields, leaving later edits to unrelated fields untouched.
func (o *operation) recover() error {
	j, e := readRecord(o.journal)
	if e != nil {
		return e
	}
	version, _ := values.Int(j["schema"])
	if version != 1 {
		return errors.New("unsupported transaction journal schema")
	}
	for _, key := range []string{"previous_state", "pending_state"} {
		v := values.Map(j[key])
		if j[key] != nil && v == nil {
			return errors.New("invalid transaction journal state")
		}
		if e := validate(o.id, v, o.config.Target); e != nil {
			return e
		}
	}
	prev, next := values.Map(j["previous_state"]), values.Map(j["pending_state"])
	var desired obj
	switch j["op"] {
	case "install":
		if next == nil {
			return errors.New("journal missing pending state")
		}
		desired = next
		if !o.matches(next, false) && (o.matches(prev, false) || o.matches(next, true)) {
			desired = prev
		}
	case "uninstall":
		if prev == nil {
			return errors.New("journal missing previous state")
		}
		if !o.matches(prev, true) || o.matches(prev, false) {
			desired = prev
		}
	default:
		return errors.New("invalid transaction journal operation")
	}
	if e = o.config.Check(); e != nil {
		return e
	}
	if e = writeRecord(o.state, desired); e != nil {
		return e
	}
	return o.journal.Remove()
}

// Use the same operation order and journal format as 1.x so either version
// can recover an interrupted upgrade. Only replace files that actually change.
func (o *operation) commit(p plan, configChanged, stateChanged bool) error {
	if err := o.config.Check(); err != nil {
		return err
	}
	if err := o.state.Check(); err != nil {
		return err
	}
	op := "install"
	if p.next == nil {
		op = "uninstall"
	}
	j := obj{"schema": 1, "op": op, "previous_state": o.previous, "pending_state": p.next}
	if err := writeRecord(o.journal, j); err != nil {
		return err
	}
	journal := o.journal
	journal.Data, _ = store.JSON(j)
	journal.Exists = true
	if stateChanged && p.next != nil {
		if err := writeRecord(o.state, p.next); err != nil {
			return errors.Join(err, journal.Remove())
		}
	}
	var err error
	if configChanged {
		err = o.config.Write(p.data)
	} else {
		err = o.config.Check()
	}
	if err != nil {
		if stateChanged && p.next != nil {
			pending := o.state
			pending.Data, _ = store.JSON(p.next)
			pending.Exists = true
			if restore := writeRecord(pending, o.previous); restore != nil {
				return errors.Join(err, restore)
			}
		}
		return errors.Join(err, journal.Remove())
	}
	if p.next == nil {
		if err = o.state.Remove(); err != nil {
			return err
		}
	}
	return journal.Remove()
}

func (o *operation) prepare(action string) (plan, error) {
	if (action == "uninstall" || action == "restore") && o.previous == nil {
		return plan{skip: true, detail: "No managed change; left settings untouched."}, nil
	}
	switch o.id {
	case "claude", "agy":
		return o.commandPlan(action)
	case "kiro":
		return o.kiroPlan(action)
	case "codex":
		return o.codexPlan(action)
	case "codex-footer":
		return o.footerPlan(action)
	}
	return plan{}, errors.New("unknown integration")
}

func Apply(id, action string, dry bool) (Result, error) {
	if action == "forget" && dry {
		return Result{}, errors.New("forget cannot be combined with a dry run")
	}
	if id == "kimi" {
		if action != "install" {
			return Result{"skipped", "No Kimi settings were changed."}, nil
		}
		if Lookup(id).Executable() == "" {
			return Result{}, errors.New("kimi command was not detected")
		}
		return Result{"builtin", "Keep the built-in Kimi toolbar. Use /usage to check quota."}, nil
	}
	if !dry {
		unlock, err := store.Lock(records(clientID(id), ".lock"))
		if err != nil {
			return Result{}, err
		}
		defer unlock()
	}
	if action == "forget" {
		for _, ext := range []string{".journal.json", ".json"} {
			f, e := store.Read(records(id, ext), true)
			if e != nil {
				return Result{}, e
			}
			if e = f.Remove(); e != nil {
				return Result{}, e
			}
		}
		return Result{"forgotten", "Discarded this recovery record without editing the client."}, nil
	}
	o, err := load(id, !dry)
	if err != nil {
		return Result{}, err
	}
	p, err := o.prepare(action)
	if err != nil {
		return Result{}, err
	}
	if p.skip {
		return Result{"skipped", p.detail}, nil
	}
	configChanged := !bytes.Equal(p.data, o.config.Data)
	a, _ := store.JSON(o.previous)
	b, _ := store.JSON(p.next)
	stateChanged := !bytes.Equal(a, b)
	if p.next != nil {
		if err := validate(id, p.next, o.config.Target); err != nil {
			return Result{}, err
		}
	}
	if !configChanged && !stateChanged {
		return Result{"unchanged", p.detail}, nil
	}
	if dry {
		op := func(changed, exists bool) string {
			if !changed {
				return "keep"
			}
			if exists {
				return "update"
			}
			return "create"
		}
		return Result{"planned", fmt.Sprintf("%s %s (%s). %s recovery record %s", op(configChanged, o.config.Exists), o.config.Path, p.detail, op(stateChanged, o.state.Exists), o.state.Path)}, nil
	}
	if err = o.commit(p, configChanged, stateChanged); err != nil {
		return Result{}, err
	}
	if p.next == nil {
		msg := "Restored " + o.config.Path
		if id == "codex" && HasRecords("codex-footer") {
			msg += ". A separate footer change remains; use llm-hud codex-footer restore."
		}
		return Result{"uninstalled", msg}, nil
	}
	return Result{"installed", p.detail}, nil
}
func HasRecords(id string) bool {
	for _, ext := range []string{".json", ".journal.json"} {
		if _, e := os.Lstat(records(id, ext)); !os.IsNotExist(e) {
			return true
		}
	}
	return false
}

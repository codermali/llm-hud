package integration

import (
	"os"
	"path/filepath"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestNoHomeNeverUsesWorkingDirectory(t *testing.T) {
	home := sandbox(t)
	dir := t.TempDir()
	t.Chdir(dir)
	for _, name := range []string{"HOME", "USERPROFILE", "LLM_HUD_HOME", "LLM_HUD_STATE_DIR", "LLM_HUD_CONFIG"} {
		t.Setenv(name, "")
	}
	for _, v := range []string{"", "relative"} {
		t.Setenv("HOME", v)
		t.Setenv("USERPROFILE", v)
		if Home() != "" || StylePath() != "" || StateDir() != "" {
			t.Fatal("relative home accepted")
		}
		for _, id := range []string{"claude", "codex", "kiro", "agy", "codex-footer"} {
			for _, action := range []string{"install", "uninstall", "forget"} {
				if _, err := Apply(id, action, false); err == nil {
					t.Fatalf("%s %s without home", id, action)
				}
			}
			if _, err := Apply(id, "install", true); err == nil {
				t.Error("unsafe dry run")
			}
		}
	}
	if files, err := os.ReadDir(dir); err != nil || len(files) != 0 {
		t.Fatalf("cwd changed %v %v", files, err)
	}
	t.Setenv("LLM_HUD_STATE_DIR", filepath.Join(home, "records"))
	t.Setenv("LLM_HUD_CLAUDE_SETTINGS", filepath.Join(home, "claude.json"))
	apply(t, "claude", "install", false)
	apply(t, "claude", "uninstall", false)
	t.Setenv("LLM_HUD_STATE_DIR", "relative")
	if _, err := Apply("claude", "install", false); err == nil {
		t.Fatal("relative recovery directory accepted")
	}
}

func TestKiroPreservesFirstSnapshotAndRepairsV200(t *testing.T) {
	for _, surface := range surfaces {
		t.Run(surface, func(t *testing.T) {
			sandbox(t)
			path := configPath("kiro")
			write(t, path, `{}`)
			apply(t, "kiro", "install", false)
			doc, _ := values.Decode([]byte(read(t, path)))
			key := "chat.statusLine." + surface
			values.Map(doc[key])["time"] = true
			data, _ := store.JSON(doc)
			write(t, path, string(data))
			for _, broken := range []bool{false, true} {
				if broken {
					m, _ := values.Decode([]byte(read(t, records("kiro", ".json"))))
					row := values.Map(values.Map(m["surfaces"])[surface])
					row["original_segments"] = obj{"time": true}
					data, _ := store.JSON(m)
					write(t, records("kiro", ".json"), string(data))
				}
				apply(t, "kiro", "install", false)
				m, _ := values.Decode([]byte(read(t, records("kiro", ".json"))))
				row := values.Map(values.Map(m["surfaces"])[surface])
				if row["original_present"] != false || len(values.Map(row["original_segments"])) != 0 {
					t.Fatal(row)
				}
				if values.Map(row["installed_segments"])["time"] != true {
					t.Fatal("lost time")
				}
			}
			apply(t, "kiro", "uninstall", false)
			final, _ := values.Decode([]byte(read(t, path)))
			if !sameValue(final, obj{key: obj{"time": true}}) {
				t.Fatal(final)
			}
		})
	}
}

func TestKiroRemovingLaterUserSwitchDoesNotResurrectIt(t *testing.T) {
	sandbox(t)
	path := configPath("kiro")
	write(t, path, "{}")
	apply(t, "kiro", "install", false)
	for _, add := range []bool{true, false} {
		doc, _ := values.Decode([]byte(read(t, path)))
		for _, key := range surfaces {
			now := values.Map(doc["chat.statusLine."+key])
			if add {
				now["time"] = true
			} else {
				delete(now, "time")
			}
		}
		raw, _ := store.JSON(doc)
		write(t, path, string(raw))
		apply(t, "kiro", "install", false)
	}
	apply(t, "kiro", "uninstall", false)
	final, err := values.Decode([]byte(read(t, path)))
	if err != nil || len(final) > 0 {
		t.Fatal(final, err)
	}
}

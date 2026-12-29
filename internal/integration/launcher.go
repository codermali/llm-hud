package integration

import (
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/values"
)

// Read only the simple command forms written by the two launchers. There is
// deliberately no expansion, command substitution, or execution here.
func commandWords(command string) []string {
	var words []string
	var part strings.Builder
	var quote rune
	started := false
	for _, r := range command {
		if r == '\n' || r == '\r' || r == 0 {
			return nil
		}
		if quote != 0 {
			if r == quote {
				quote = 0
			} else {
				part.WriteRune(r)
			}
			continue
		}
		switch r {
		case '\'', '"':
			quote = r
			started = true
		case ' ', '\t':
			if started {
				words = append(words, part.String())
				part.Reset()
				started = false
			}
		case '|', ';', '&', '<', '>', '(', ')', '\x60':
			return nil
		default:
			part.WriteRune(r)
			started = true
		}
	}
	if quote != 0 {
		return nil
	}
	if started {
		words = append(words, part.String())
	}
	return words
}

func baseName(s string) string {
	return strings.ToLower(filepath.Base(strings.ReplaceAll(s, `\`, "/")))
}

var pythonName = regexp.MustCompile(`^(python([0-9]+(\.[0-9]+)*)?|py)(\.exe|\.cmd|\.bat)?$`)
var launcherName = regexp.MustCompile(`^llm[-_]hud(\.exe|\.cmd|\.bat|\.cli)?$`)
var assignment = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]*=`)

func rendererPrefix(command string) []string {
	words := commandWords(command)
	if len(words) > 0 && strings.EqualFold(words[0], "call") {
		words = words[1:]
	}
	if len(words) < 3 {
		return nil
	}
	rest := words
	if rest[len(rest)-1] == "--no-color" {
		rest = rest[:len(rest)-1]
	}
	if len(rest) < 3 {
		return nil
	}
	provider := rest[len(rest)-1]
	if provider != "claude" && provider != "agy" {
		return nil
	}
	rest = rest[:len(rest)-1]
	if rest[len(rest)-1] == "--no-color" {
		rest = rest[:len(rest)-1]
	}
	if len(rest) < 2 || rest[len(rest)-1] != "render" {
		return nil
	}
	return rest[:len(rest)-1]
}

func isHUDCommand(command string) bool {
	prefix := rendererPrefix(command)
	if len(prefix) > 0 && baseName(prefix[0]) == "env" {
		prefix = prefix[1:]
	}
	for len(prefix) > 0 && assignment.MatchString(prefix[0]) {
		prefix = prefix[1:]
	}
	if len(prefix) == 1 {
		return launcherName.MatchString(baseName(prefix[0]))
	}
	if len(prefix) < 2 {
		return false
	}
	if len(prefix) == 4 && prefix[1] == "-I" && prefix[2] == "-B" {
		return launcherName.MatchString(baseName(prefix[3]))
	}
	if !pythonName.MatchString(baseName(prefix[0])) {
		return false
	}
	prefix = prefix[1:]
	for len(prefix) > 1 && (prefix[0] == "-I" || prefix[0] == "-B") {
		prefix = prefix[1:]
	}
	if len(prefix) == 2 && prefix[0] == "-m" {
		return prefix[1] == "llm_hud" || prefix[1] == "llm_hud.cli"
	}
	return len(prefix) == 1 && launcherName.MatchString(baseName(prefix[0]))
}

func scriptAvailable(path string) bool {
	info, e := os.Stat(path)
	return e == nil && info.Mode().IsRegular() && info.Mode().Perm()&0444 != 0
}

// Validate the outer executable as well as the script. Bash and Python
// require readable scripts, which need not have their own execute bit.
func commandAvailable(id string, record obj) bool {
	cmd := values.Text(record["installed_command"])
	if !strings.HasSuffix(cmd, " render "+id) {
		return false
	}
	prefix := rendererPrefix(cmd)
	if len(prefix) != 1 && !(len(prefix) == 4 && prefix[1] == "-I" && prefix[2] == "-B") {
		return false
	}
	if _, err := exec.LookPath(prefix[0]); err != nil {
		return false
	}
	return len(prefix) == 1 || scriptAvailable(prefix[3])
}

package integration

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"reflect"
	"slices"
	"sort"
	"strings"

	"github.com/pelletier/go-toml/v2"
	"github.com/pelletier/go-toml/v2/unstable"
)

func parseTOML(data []byte) (obj, error) {
	m := obj{}
	if bytes.HasPrefix(data, []byte{0xef, 0xbb, 0xbf}) {
		return nil, errors.New("remove UTF-8 BOM from Codex config")
	}
	if e := toml.Unmarshal(data, &m); e != nil {
		return nil, e
	}
	return m, nil
}
func sameValue(a, b any) bool {
	switch x := a.(type) {
	case obj:
		y, ok := b.(obj)
		if !ok || len(x) != len(y) {
			return false
		}
		for k, v := range x {
			w, ok := y[k]
			if !ok || !sameValue(v, w) {
				return false
			}
		}
		return true
	case []any:
		y, ok := b.([]any)
		if !ok || len(x) != len(y) {
			return false
		}
		for i, v := range x {
			if !sameValue(v, y[i]) {
				return false
			}
		}
		return true
	case float64:
		if y, ok := b.(float64); ok && math.IsNaN(x) && math.IsNaN(y) {
			return true
		}
	}
	return reflect.DeepEqual(a, b)
}

// Emit only strings, string arrays and the inline tables we own.
func encodeValue(v any) (string, error) {
	switch x := v.(type) {
	case string:
		b, e := json.Marshal(x)
		return strings.ReplaceAll(string(b), "\x7f", `\u007f`), e
	case []any:
		var entries []string
		for _, v := range x {
			if _, ok := v.(string); !ok {
				return "", errors.New("invalid TOML array element")
			}
			s, e := encodeValue(v)
			if e != nil {
				return "", e
			}
			entries = append(entries, s)
		}
		return "[" + strings.Join(entries, ", ") + "]", nil
	case obj:
		var parts []string
		for key, v := range x {
			val, e := encodeValue(v)
			if e != nil {
				return "", e
			}
			k, _ := encodeValue(key)
			parts = append(parts, k+" = "+val)
		}
		sort.Strings(parts)
		return "{ " + strings.Join(parts, ", ") + " }", nil
	}
	return "", errors.New("unsupported TOML value")
}

type location struct {
	start, end, insert int
	dotted             bool
}

func lineStart(b []byte, offset int) int { return bytes.LastIndexByte(b[:offset], '\n') + 1 }
func lineEnd(b []byte, offset int) int {
	n := bytes.IndexByte(b[offset:], '\n')
	if n < 0 {
		return len(b)
	}
	return offset + n + 1
}

// The parser identifies real assignments (including quoted and dotted keys).
// Determine the end by parsing complete lines, never by matching brackets in
// arbitrary strings or comments. Check the complete document after editing.
func locate(data []byte, table, key string) (location, error) {
	var parser unstable.Parser
	parser.Reset(data)
	var prefix []string
	at := location{start: -1, insert: -1}
	for parser.NextExpression() {
		n := parser.Expression()
		var fields []string
		pos := -1
		for k := n.Key(); k.Next(); {
			node := k.Node()
			if pos < 0 {
				pos = int(node.Raw.Offset)
			}
			fields = append(fields, string(node.Data))
		}
		if pos < 0 || pos >= len(data) {
			return at, errors.New("cannot locate TOML key")
		}
		if n.Kind != unstable.KeyValue {
			prefix = fields
			if n.Kind == unstable.Table && slices.Equal(prefix, []string{table}) {
				at.insert = lineEnd(data, pos)
			}
			continue
		}
		path := append(slices.Clone(prefix), fields...)
		if !slices.Equal(path, []string{table, key}) {
			continue
		}
		at.start = lineStart(data, pos)
		at.dotted = len(prefix) == 0
		end := lineEnd(data, pos)
		for i := 0; i < 4096 && end-at.start <= 1<<20; i++ {
			if _, e := parseTOML(data[at.start:end]); e == nil {
				at.end = end
				return at, nil
			}
			if end == len(data) {
				break
			}
			end = lineEnd(data, end)
		}
		return at, errors.New("cannot isolate Codex assignment")
	}
	return at, parser.Error()
}

func editTOML(data []byte, table, key string, v any) ([]byte, error) {
	before, e := parseTOML(data)
	if e != nil {
		return nil, e
	}
	section, ok := before[table].(obj)
	if !ok && before[table] != nil {
		return nil, fmt.Errorf("expected [%s] table", table)
	}
	if section == nil {
		section = obj{}
		before[table] = section
	}
	if sameValue(section[key], v) {
		return data, nil
	}
	at, e := locate(data, table, key)
	if e != nil {
		return nil, e
	}
	if section[key] != nil && at.start < 0 {
		return nil, fmt.Errorf("cannot safely edit inline or nested %s.%s", table, key)
	}
	newline := "\n"
	if bytes.Contains(data, []byte("\r\n")) {
		newline = "\r\n"
	}
	var replacement string
	if v == nil {
		delete(section, key)
		if at.dotted && len(section) == 0 {
			delete(before, table)
		}
	} else {
		section[key] = v
		encoded, e := encodeValue(v)
		if e != nil {
			return nil, e
		}
		name := key
		if at.start < 0 {
			at.start = max(0, at.insert)
			at.end = at.start
			at.dotted = at.insert < 0
			if at.start > 0 && data[at.start-1] != '\n' {
				replacement = newline
			}
		}
		if at.dotted {
			name = table + "." + key
		}
		replacement += name + " = " + encoded + newline
	}
	if at.start < 0 {
		return nil, errors.New("missing TOML assignment")
	}
	output := bytes.Join([][]byte{data[:at.start], []byte(replacement), data[at.end:]}, nil)
	after, e := parseTOML(output)
	if e != nil || !sameValue(before, after) {
		return nil, fmt.Errorf("cannot safely change only %s.%s", table, key)
	}
	return output, nil
}

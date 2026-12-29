// Package values decodes external JSON without losing integer precision or
// silently choosing between duplicate configuration keys.
package values

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"math"
	"strconv"
	"unicode/utf8"
)

type Object = map[string]any

// encoding/json substitutes U+FFFD for isolated UTF-16 surrogates. A
// configuration edit must reject lossy input before touching any fields.
// Skip escaped backslashes so a literal "\\uD800" remains ordinary text.
func validSurrogates(data []byte) bool {
	for {
		i := bytes.IndexByte(data, '\\')
		if i < 0 {
			return true
		}
		data = data[i:]
		if len(data) < 2 {
			return false
		}
		if data[1] != 'u' {
			data = data[2:]
			continue
		}
		if len(data) < 6 {
			return false
		}
		if data[2] != 'd' && data[2] != 'D' {
			data = data[6:]
			continue
		}
		unit, err := strconv.ParseUint(string(data[2:6]), 16, 16)
		if err != nil {
			return false
		}
		data = data[6:]
		switch {
		case unit < 0xd800:
			continue
		case unit >= 0xdc00:
			return false
		}
		if len(data) < 6 || data[0] != '\\' || data[1] != 'u' {
			return false
		}
		low, err := strconv.ParseUint(string(data[2:6]), 16, 16)
		if err != nil || low < 0xdc00 || low > 0xdfff {
			return false
		}
		data = data[6:]
	}
}

func Decode(data []byte) (Object, error) {
	if !utf8.Valid(data) {
		return nil, errors.New("invalid UTF-8")
	}
	if !validSurrogates(data) {
		return nil, errors.New("invalid Unicode escape or unpaired surrogate")
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.UseNumber()
	v, err := read(dec, 0)
	if err != nil {
		return nil, err
	}
	m, ok := v.(Object)
	if !ok {
		return nil, errors.New("expected a JSON object")
	}
	if _, err = dec.Token(); err != io.EOF {
		return nil, errors.New("extra data after JSON object")
	}
	return m, nil
}

func read(dec *json.Decoder, depth int) (any, error) {
	if depth > 128 {
		return nil, errors.New("excessive JSON nesting")
	}
	t, err := dec.Token()
	if err != nil {
		return nil, err
	}
	switch t {
	case json.Delim('{'):
		m := Object{}
		for dec.More() {
			key, err := dec.Token()
			if err != nil {
				return nil, err
			}
			k, ok := key.(string)
			if !ok {
				return nil, errors.New("invalid object key")
			}
			if _, found := m[k]; found {
				return nil, errors.New("duplicate JSON key")
			}
			v, err := read(dec, depth+1)
			if err != nil {
				return nil, err
			}
			m[k] = v
		}
		_, err = dec.Token()
		return m, err
	case json.Delim('['):
		a := []any{}
		for dec.More() {
			v, err := read(dec, depth+1)
			if err != nil {
				return nil, err
			}
			a = append(a, v)
		}
		_, err = dec.Token()
		return a, err
	default:
		return t, nil
	}
}

func Map(v any) Object  { m, _ := v.(Object); return m }
func Text(v any) string { s, _ := v.(string); return s }
func List(v any) []any  { a, _ := v.([]any); return a }
func Num(v any) (float64, bool) {
	var f float64
	switch n := v.(type) {
	case json.Number:
		var e error
		f, e = n.Float64()
		if e != nil {
			return 0, false
		}
	case float64:
		f = n
	case int:
		f = float64(n)
	case int64:
		f = float64(n)
	default:
		return 0, false
	}
	return f, !math.IsNaN(f) && !math.IsInf(f, 0)
}
func Int(v any) (int, bool) {
	if n, ok := v.(int); ok {
		return n, true
	}
	n, ok := v.(json.Number)
	if !ok {
		return 0, false
	}
	i, e := strconv.Atoi(n.String())
	return i, e == nil
}

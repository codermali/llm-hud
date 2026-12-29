package hud

import (
	"errors"
	"fmt"
	"slices"

	"github.com/codermali/llm-hud/v2/internal/values"
)

type object = values.Object

type Style struct {
	Header, Windows           []string
	Effort, Reset, Age, Color bool
	Density                   string
	Palette                   map[string]string
}

type Styles map[string]Style

var tones = map[string]string{"black": "30", "red": "31", "green": "32", "yellow": "33", "blue": "34", "magenta": "35", "cyan": "36", "white": "37", "status-model": "1;38;5;208", "status-metadata": "2"}

func Default() Style {
	return Style{[]string{"provider", "model", "cwd"}, nil, true, true, true, true, "auto", map[string]string{"accent": "status-model", "normal": "green", "warning": "yellow", "critical": "red"}}
}

var windowLabels = []string{"ctx", "5h", "7d", "spend", "other"}

func ParseStyles(data []byte) (Styles, error) {
	m, err := values.Decode(data)
	if err != nil {
		return nil, err
	}
	if v, ok := m["schema"]; ok {
		if n, _ := values.Int(v); n != 1 {
			return nil, errors.New("unsupported display schema")
		}
	}
	overrides := values.Map(m["providers"])
	if _, ok := m["providers"]; ok && overrides == nil {
		return nil, errors.New("providers must be an object")
	}
	delete(m, "schema")
	delete(m, "providers")
	result := Styles{}
	for _, p := range []string{"claude", "agy", "codex"} {
		style := Default()
		if err := style.merge(m); err != nil {
			return nil, err
		}
		if raw, ok := overrides[p]; ok {
			if err := style.merge(values.Map(raw)); err != nil {
				return nil, fmt.Errorf("providers.%s: %w", p, err)
			}
			delete(overrides, p)
		}
		result[p] = style
	}
	if len(overrides) > 0 {
		return nil, errors.New("unknown display provider")
	}
	return result, nil
}

func (s *Style) merge(m object) error {
	if m == nil {
		return errors.New("expected a display settings object")
	}
	for key, raw := range m {
		switch key {
		case "header", "windows":
			allowed := Default().Header
			if key == "windows" {
				allowed = windowLabels
			}
			a := values.List(raw)
			if a == nil {
				return fmt.Errorf("%s must be an array", key)
			}
			fields := []string{}
			for _, item := range a {
				name := values.Text(item)
				if !slices.Contains(allowed, name) || slices.Contains(fields, name) {
					return fmt.Errorf("unknown or repeated field in %s", key)
				}
				fields = append(fields, name)
			}
			if key == "header" {
				s.Header = fields
			} else {
				s.Windows = fields
			}
		case "density":
			s.Density = values.Text(raw)
			if !slices.Contains([]string{"auto", "compact", "text"}, s.Density) {
				return errors.New("invalid display density")
			}
		case "show_effort", "show_reset", "show_age", "color":
			v, ok := raw.(bool)
			if !ok {
				return fmt.Errorf("%s must be a boolean", key)
			}
			target := map[string]*bool{"show_effort": &s.Effort, "show_reset": &s.Reset, "show_age": &s.Age, "color": &s.Color}
			*target[key] = v
		case "colors":
			colors := values.Map(raw)
			if colors == nil {
				return errors.New("invalid colors")
			}
			for k, v := range colors {
				name := values.Text(v)
				if _, ok := s.Palette[k]; !ok || tones[name] == "" || len(tones[name]) != 2 {
					return errors.New("invalid display color")
				}
				s.Palette[k] = name
			}
		default:
			return fmt.Errorf("unknown setting %q", key)
		}
	}
	if len(s.Header) == 0 && s.Windows != nil && len(s.Windows) == 0 {
		return errors.New("at least one field must remain visible")
	}
	return nil
}

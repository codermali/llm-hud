package values

import (
	"encoding/json"
	"strings"
	"testing"
)

func TestStrictJSON(t *testing.T) {
	for _, v := range []string{`{"a":[{"x":1,"x":2}]}`, `{"a":1}{}`, `[]`, `{"a":NaN}`, strings.Repeat("[", 160), "\xff"} {
		if _, e := Decode([]byte(v)); e == nil {
			t.Errorf("accepted %q", v)
		}
	}
	b, e := Decode([]byte(`{"id":9007199254740993}`))
	if e != nil || b["id"] != json.Number("9007199254740993") {
		t.Fatalf("precision lost: %v", b)
	}
}

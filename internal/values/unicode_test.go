package values

import "testing"

func TestSurrogateValidation(t *testing.T) {
	for _, data := range []string{`{"a":"\ud800"}`, `{"a":"\uDC00"}`, `{"\uDFFF":1}`, `{"a":"\ud800\\udc00"}`, `{"a":"\ud800\u1234"}`} {
		if _, e := Decode([]byte(data)); e == nil {
			t.Error(data)
		}
	}
	for _, data := range []string{`{"a":"\uD83D\uDE01"}`, `{"a":"\\uD800"}`, `{"a":"\\\\uDC00"}`, `{"a":"合法\uD7FF\uFFFD"}`} {
		if _, e := Decode([]byte(data)); e != nil {
			t.Errorf("%s: %v", data, e)
		}
	}
}

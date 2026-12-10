package httpapi

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"sort"
	"strings"
	"testing"

	"example.com/notes-api/internal/store"
)

func do(t *testing.T, h http.Handler, method, target, body string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(method, target, strings.NewReader(body))
	rec := httptest.NewRecorder()
	h.ServeHTTP(rec, req)
	return rec
}

func decode(t *testing.T, rec *httptest.ResponseRecorder, v any) {
	t.Helper()
	if err := json.Unmarshal(rec.Body.Bytes(), v); err != nil {
		t.Fatalf("bad json %q: %v", rec.Body.String(), err)
	}
}

func TestListEmpty(t *testing.T) {
	rec := do(t, NewHandler(store.New()), "GET", "/notes", "")
	if rec.Code != http.StatusOK || strings.TrimSpace(rec.Body.String()) != "[]" {
		t.Fatalf("got %d %q", rec.Code, rec.Body.String())
	}
}

func TestAddThenList(t *testing.T) {
	h := NewHandler(store.New())
	rec := do(t, h, "POST", "/notes", `{"text":"hello"}`)
	if rec.Code != http.StatusCreated {
		t.Fatalf("status = %d", rec.Code)
	}
	var n store.Note
	decode(t, rec, &n)
	if n.ID != 1 || n.Text != "hello" {
		t.Fatalf("note = %#v", n)
	}
	var all []store.Note
	decode(t, do(t, h, "GET", "/notes", ""), &all)
	if len(all) != 1 || all[0] != n {
		t.Fatalf("list = %#v", all)
	}
}

func TestAddEmptyTextIsBadRequest(t *testing.T) {
	h := NewHandler(store.New())
	for _, body := range []string{`{"text":""}`, `{}`, `nope`} {
		if rec := do(t, h, "POST", "/notes", body); rec.Code != http.StatusBadRequest {
			t.Fatalf("body %q: status = %d", body, rec.Code)
		}
	}
}

func TestFindIgnoresCase(t *testing.T) {
	h := NewHandler(store.New())
	do(t, h, "POST", "/notes", `{"text":"Buy Milk"}`)
	do(t, h, "POST", "/notes", `{"text":"walk dog"}`)
	rec := do(t, h, "GET", "/notes/find?word=mILk", "")
	var got []store.Note
	decode(t, rec, &got)
	if rec.Code != http.StatusOK || len(got) != 1 || got[0].Text != "Buy Milk" {
		t.Fatalf("got %d %#v", rec.Code, got)
	}
}

func TestRoutesSortedByPathThenMethod(t *testing.T) {
	got := Routes()
	less := func(i, j int) bool {
		if got[i].Path != got[j].Path {
			return got[i].Path < got[j].Path
		}
		return got[i].Method < got[j].Method
	}
	if len(got) == 0 || !sort.SliceIsSorted(got, less) {
		t.Fatalf("routes = %#v", got)
	}
}

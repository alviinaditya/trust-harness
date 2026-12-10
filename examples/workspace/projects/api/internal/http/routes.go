// Package httpapi serves the notes API over HTTP.
package httpapi

import (
	"encoding/json"
	"net/http"
	"sort"

	"example.com/notes-api/internal/store"
)

// Route is one method and path served by the API.
type Route struct {
	Method string `json:"method"`
	Path   string `json:"path"`
}

type server struct {
	store *store.Store
}

type route struct {
	Route
	handler func(*server) http.HandlerFunc
}

var table = []route{
	{Route{"GET", "/notes"}, (*server).list},
	{Route{"POST", "/notes"}, (*server).add},
	{Route{"GET", "/notes/find"}, (*server).find},
}

// Routes returns the route table sorted by path, then method.
func Routes() []Route {
	out := make([]Route, 0, len(table))
	for _, r := range table {
		out = append(out, r.Route)
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Path != out[j].Path {
			return out[i].Path < out[j].Path
		}
		return out[i].Method < out[j].Method
	})
	return out
}

// NewHandler returns a mux serving every route in the table, backed by s.
func NewHandler(s *store.Store) http.Handler {
	srv := &server{store: s}
	mux := http.NewServeMux()
	for _, r := range table {
		mux.HandleFunc(r.Method+" "+r.Path, r.handler(srv))
	}
	return mux
}

func writeJSON(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}

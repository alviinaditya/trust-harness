// Command notes-api serves the notes API.
package main

import (
	"flag"
	"log"
	"net/http"

	httpapi "example.com/notes-api/internal/http"
	"example.com/notes-api/internal/store"
)

func main() {
	addr := flag.String("addr", "127.0.0.1:8081", "listen address")
	flag.Parse()
	log.Fatal(http.ListenAndServe(*addr, httpapi.NewHandler(store.New())))
}

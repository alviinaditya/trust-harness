// Command routes prints the API route table as JSON.
package main

import (
	"encoding/json"
	"fmt"
	"os"

	httpapi "example.com/notes-api/internal/http"
)

func main() {
	out, err := json.Marshal(struct {
		Routes []httpapi.Route `json:"routes"`
	}{httpapi.Routes()})
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
	fmt.Println(string(out))
}

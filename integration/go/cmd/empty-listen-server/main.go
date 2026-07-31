// empty-listen-server serves the native empty-capabilities MCP test fixture.
package main

import (
	"flag"
	"fmt"
	"log"
	"net/http"
	"strings"

	"discover-testing/integration/go/emptyserver"
)

func main() {
	addr := flag.String("addr", "127.0.0.1:8080", "listen address")
	path := flag.String("path", "/mcp", "Streamable HTTP endpoint path")
	flag.Parse()

	if !strings.HasPrefix(*path, "/") {
		log.Fatal("-path must start with /")
	}
	mux := http.NewServeMux()
	mux.Handle(*path, emptyserver.NewHandler())
	fmt.Printf("empty-capabilities MCP 2026-07-28 server listening at http://%s%s\n", *addr, *path)
	fmt.Println("subscriptions/listen: acknowledges {} and completes immediately")
	log.Fatal(http.ListenAndServe(*addr, mux))
}

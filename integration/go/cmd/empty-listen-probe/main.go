// empty-listen-probe checks the baseline 2026 subscriptions/listen behavior.
package main

import (
	"context"
	"encoding/json"
	"flag"
	"fmt"
	"log"
	"os"
	"time"

	"discover-testing/integration/go/probe"
)

func main() {
	endpoint := flag.String("endpoint", "http://127.0.0.1:8080/mcp", "Streamable HTTP MCP endpoint")
	timeout := flag.Duration("timeout", 3*time.Second, "overall timeout")
	ackTimeout := flag.Duration("ack-timeout", 0, "acknowledgement wait (default: one third of overall timeout, max 1s)")
	lifecycle := flag.String("listen-lifecycle", string(probe.ListenImmediate), "expected empty-listen lifecycle: immediate or retained")
	listenWindow := flag.Duration("listen-window", 350*time.Millisecond, "completion/retention observation window")
	flag.Parse()

	report, err := probe.Run(context.Background(), probe.Config{
		Endpoint:          *endpoint,
		Timeout:           *timeout,
		AckTimeout:        *ackTimeout,
		ExpectedLifecycle: probe.ListenLifecycle(*lifecycle),
		ListenWindow:      *listenWindow,
	})
	if encodeErr := json.NewEncoder(os.Stdout).Encode(report); encodeErr != nil {
		log.Fatal(encodeErr)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "probe failed:", err)
		os.Exit(1)
	}
}

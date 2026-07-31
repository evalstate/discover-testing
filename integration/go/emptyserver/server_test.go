package emptyserver_test

import (
	"context"
	"net/http/httptest"
	"testing"
	"time"

	"discover-testing/integration/go/emptyserver"
	"discover-testing/integration/go/probe"
)

func TestEmptyCapabilitiesAutoListenAcknowledgesAndCompletes(t *testing.T) {
	httpServer := httptest.NewServer(emptyserver.NewHandler())
	defer httpServer.Close()

	report, err := probe.Run(context.Background(), probe.Config{
		Endpoint: httpServer.URL,
		Timeout:  3 * time.Second,
	})
	if err != nil {
		t.Fatalf("probe.Run: %v\nreport: %#v", err, report)
	}
	if report.Connect.ProtocolVersion != "2026-07-28" {
		t.Errorf("protocol version = %q, want 2026-07-28", report.Connect.ProtocolVersion)
	}
	if report.Connect.Capabilities == nil {
		t.Fatal("server/discover did not return capabilities")
	}
	if got := report.Connect.Capabilities; got.Tools != nil || got.Prompts != nil ||
		got.Resources != nil || got.Logging != nil || got.Completions != nil ||
		len(got.Experimental) != 0 || len(got.Extensions) != 0 {
		t.Errorf("capabilities = %#v, want empty object", got)
	}
	if !report.Listen.AckObserved {
		t.Fatal("subscriptions/listen acknowledgement was not observed by middleware")
	}
	if got := report.Listen.AgreedNotifications; got == nil ||
		got.ToolsListChanged || got.PromptsListChanged || got.ResourcesListChanged ||
		len(got.ResourceSubscriptions) != 0 {
		t.Errorf("agreed notifications = %#v, want empty set", got)
	}
	if !report.Listen.CompletionObserved {
		t.Fatalf("listen did not complete gracefully: %s", report.Listen.CompletionError)
	}
	if !report.FollowUp.OK {
		t.Fatalf("follow-up ping failed: %s", report.FollowUp.Error)
	}
}

// Package emptyserver provides the deliberately minimal MCP 2026-07-28
// Streamable HTTP fixture used by this integration test.
package emptyserver

import (
	"net/http"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

// New returns a server which explicitly advertises no optional MCP
// capabilities. In particular, it does not opt into any notification type.
//
// The 2026-07-28 baseline subscriptions/listen method remains available: the
// SDK acknowledges every listen request with an empty agreed notification set,
// then returns the normal SubscriptionsListenResult immediately.
func New() *mcp.Server {
	return mcp.NewServer(
		&mcp.Implementation{
			Name:    "empty-capabilities-streamable-http",
			Version: "2026-07-28",
		},
		&mcp.ServerOptions{
			// A non-nil, zero-valued capabilities object overrides the SDK's
			// historical default {"logging":{}}.
			Capabilities: &mcp.ServerCapabilities{},
		},
	)
}

// NewHandler returns a native, sessionless MCP Streamable HTTP handler for
// New. Stateless mode is the 2026-07-28 server/discover and per-request
// subscriptions/listen model.
func NewHandler() http.Handler {
	server := New()
	return mcp.NewStreamableHTTPHandler(
		func(*http.Request) *mcp.Server { return server },
		&mcp.StreamableHTTPOptions{Stateless: true},
	)
}

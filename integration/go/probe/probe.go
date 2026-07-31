// Package probe runs a public-API-only Go SDK check against the empty
// Streamable HTTP fixture (or a compatible remote endpoint).
package probe

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"
	"sync"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const subscriptionsAcknowledged = "notifications/subscriptions/acknowledged"

// ListenLifecycle describes the server behavior the probe is expected to
// observe after an empty acknowledgement.
type ListenLifecycle string

const (
	// ListenImmediate expects the server to send a graceful final result.
	ListenImmediate ListenLifecycle = "immediate"
	// ListenRetained expects the SSE response to remain active for a bounded
	// observation window.
	ListenRetained ListenLifecycle = "retained"
)

// Config controls a Probe run.
type Config struct {
	Endpoint string
	// Timeout bounds connection, acknowledgement, completion, and ping. Zero
	// uses three seconds.
	Timeout time.Duration
	// AckTimeout bounds the wait for the listen acknowledgment while preserving
	// time to test whether the session remains usable after a rejection. Zero
	// uses one third of Timeout, capped at one second.
	AckTimeout time.Duration
	// ExpectedLifecycle selects whether an empty acknowledgement should be
	// followed by immediate completion or a retained SSE response.
	ExpectedLifecycle ListenLifecycle
	// ListenWindow bounds completion/retention observation. Zero uses 350ms.
	ListenWindow time.Duration
}

// Operation records one public SDK operation.
type Operation struct {
	OK    bool   `json:"ok"`
	Error string `json:"error,omitempty"`
}

// Connect records the negotiated server/discover result.
type Connect struct {
	Operation
	ProtocolVersion string                  `json:"protocol_version,omitempty"`
	ServerName      string                  `json:"server_name,omitempty"`
	ServerVersion   string                  `json:"server_version,omitempty"`
	Capabilities    *mcp.ServerCapabilities `json:"capabilities,omitempty"`
}

// Listen records both the SDK middleware observation and the completed
// Streamable HTTP response. Completion is not exposed as a public
// ClientSession callback, so it is observed from a transparent public
// http.RoundTripper wrapper while the official SDK consumes the stream.
type Listen struct {
	RequestedByAutoListen string                         `json:"requested_by_auto_listen"`
	AckObserved           bool                           `json:"ack_observed"`
	AgreedNotifications   *mcp.NotificationSubscriptions `json:"agreed_notifications,omitempty"`
	SubscriptionID        any                            `json:"subscription_id,omitempty"`
	ResponseStatus        int                            `json:"response_status,omitempty"`
	ResponseContentType   string                         `json:"response_content_type,omitempty"`
	ExpectedLifecycle     ListenLifecycle                `json:"expected_lifecycle"`
	ObservationWindowMS   int64                          `json:"observation_window_ms"`
	RemainedOpen          bool                           `json:"remained_open_through_window"`
	CompletionObserved    bool                           `json:"completion_observed"`
	CompletionError       string                         `json:"completion_error,omitempty"`
}

// Report is emitted by the command as JSON and is also useful to tests.
type Report struct {
	Endpoint string    `json:"endpoint"`
	Connect  Connect   `json:"connect"`
	Listen   Listen    `json:"listen"`
	FollowUp Operation `json:"follow_up_list_tools"`
	Close    Operation `json:"close"`
}

type ackEvent struct {
	notifications mcp.NotificationSubscriptions
	subscription  any
}

// Run connects through the official Go SDK public API. ResourceListChangedHandler
// intentionally causes Client.Connect to issue the 2026 auto-listen request.
// Against the empty fixture it must receive an empty ack and then a graceful
// completion, after which ListTools verifies the client remains usable.
func Run(parent context.Context, cfg Config) (Report, error) {
	report := Report{
		Endpoint: cfg.Endpoint,
		Listen: Listen{
			RequestedByAutoListen: "ResourceListChangedHandler",
			ExpectedLifecycle:     cfg.ExpectedLifecycle,
		},
	}
	if cfg.Endpoint == "" {
		return report, fmt.Errorf("probe endpoint is required")
	}
	if cfg.Timeout <= 0 {
		cfg.Timeout = 3 * time.Second
	}
	if cfg.AckTimeout <= 0 {
		cfg.AckTimeout = cfg.Timeout / 3
		if cfg.AckTimeout > time.Second {
			cfg.AckTimeout = time.Second
		}
	}
	if cfg.ExpectedLifecycle == "" {
		cfg.ExpectedLifecycle = ListenImmediate
		report.Listen.ExpectedLifecycle = cfg.ExpectedLifecycle
	}
	if cfg.ExpectedLifecycle != ListenImmediate && cfg.ExpectedLifecycle != ListenRetained {
		return report, fmt.Errorf("unknown listen lifecycle %q", cfg.ExpectedLifecycle)
	}
	if cfg.ListenWindow <= 0 {
		cfg.ListenWindow = 350 * time.Millisecond
	}
	report.Listen.ObservationWindowMS = cfg.ListenWindow.Milliseconds()
	ctx, cancel := context.WithTimeout(parent, cfg.Timeout)
	defer cancel()

	ackEvents := make(chan ackEvent, 1)
	recorder := newListenRecorder(http.DefaultTransport)
	client := mcp.NewClient(
		&mcp.Implementation{Name: "empty-listen-probe", Version: "2026-07-28"},
		&mcp.ClientOptions{
			Capabilities: &mcp.ClientCapabilities{},
			// This public handler causes the SDK's 2026 auto-listen path. It
			// should not fire because the fixture agrees to no notifications.
			ResourceListChangedHandler: func(context.Context, *mcp.ResourceListChangedRequest) {},
		},
	)
	client.AddReceivingMiddleware(func(next mcp.MethodHandler) mcp.MethodHandler {
		return func(ctx context.Context, method string, req mcp.Request) (mcp.Result, error) {
			if method == subscriptionsAcknowledged {
				if params, ok := req.GetParams().(*mcp.SubscriptionsAcknowledgedParams); ok && params != nil {
					select {
					case ackEvents <- ackEvent{
						notifications: params.Notifications,
						subscription:  params.Meta[mcp.MetaKeySubscriptionID],
					}:
					default:
					}
				}
			}
			return next(ctx, method, req)
		}
	})

	session, err := client.Connect(ctx, &mcp.StreamableClientTransport{
		Endpoint:   cfg.Endpoint,
		HTTPClient: &http.Client{Transport: recorder},
	}, nil)
	if err != nil {
		report.Connect.Error = err.Error()
		return report, fmt.Errorf("Connect: %w", err)
	}
	report.Connect.OK = true
	if initialized := session.InitializeResult(); initialized != nil {
		report.Connect.ProtocolVersion = initialized.ProtocolVersion
		report.Connect.Capabilities = initialized.Capabilities
		if initialized.ServerInfo != nil {
			report.Connect.ServerName = initialized.ServerInfo.Name
			report.Connect.ServerVersion = initialized.ServerInfo.Version
		}
	}

	ackTimer := time.NewTimer(cfg.AckTimeout)
	select {
	case ack := <-ackEvents:
		if !ackTimer.Stop() {
			<-ackTimer.C
		}
		report.Listen.AckObserved = true
		report.Listen.AgreedNotifications = &ack.notifications
		report.Listen.SubscriptionID = ack.subscription
	case <-ackTimer.C:
		report.Listen.CompletionError = "acknowledgement not received within " + cfg.AckTimeout.String()
	case <-ctx.Done():
		report.Listen.CompletionError = "acknowledgement not received: " + ctx.Err().Error()
	}

	if ctx.Err() == nil {
		select {
		case start := <-recorder.started:
			report.Listen.ResponseStatus = start.status
			report.Listen.ResponseContentType = start.contentType
		case <-ctx.Done():
			if report.Listen.CompletionError == "" {
				report.Listen.CompletionError = "listen response did not start: " + ctx.Err().Error()
			}
		}
	}

	if ctx.Err() == nil && report.Listen.AckObserved {
		timer := time.NewTimer(cfg.ListenWindow)
		select {
		case wire := <-recorder.results:
			report.Listen.CompletionObserved = hasJSONRPCResult(wire.body)
			if !report.Listen.CompletionObserved && report.Listen.CompletionError == "" {
				report.Listen.CompletionError = "listen response ended without a JSON-RPC result"
			}
			if !timer.Stop() {
				<-timer.C
			}
		case <-timer.C:
			report.Listen.RemainedOpen = true
			if cfg.ExpectedLifecycle == ListenImmediate && report.Listen.CompletionError == "" {
				report.Listen.CompletionError = "listen response remained open through " + cfg.ListenWindow.String()
			}
		case <-ctx.Done():
			if !timer.Stop() {
				<-timer.C
			}
			if report.Listen.CompletionError == "" {
				report.Listen.CompletionError = "listen response did not complete: " + ctx.Err().Error()
			}
		}
	}

	if _, err := session.ListTools(ctx, nil); err != nil {
		report.FollowUp.Error = err.Error()
	} else {
		report.FollowUp.OK = true
	}
	if err := session.Close(); err != nil {
		report.Close.Error = err.Error()
	} else {
		report.Close.OK = true
	}

	if !report.Listen.AckObserved {
		return report, fmt.Errorf("subscriptions/listen was not acknowledged: %s", report.Listen.CompletionError)
	}
	if cfg.ExpectedLifecycle == ListenImmediate && !report.Listen.CompletionObserved {
		return report, fmt.Errorf("subscriptions/listen did not complete gracefully: %s", report.Listen.CompletionError)
	}
	if cfg.ExpectedLifecycle == ListenRetained && !report.Listen.RemainedOpen {
		return report, fmt.Errorf("subscriptions/listen did not remain open through %s: %s", cfg.ListenWindow, report.Listen.CompletionError)
	}
	if !report.FollowUp.OK {
		return report, fmt.Errorf("follow-up tools/list: %s", report.FollowUp.Error)
	}
	return report, nil
}

type listenWire struct {
	body []byte
}

type listenStart struct {
	status      int
	contentType string
}

// listenRecorder is a transparent RoundTripper. It only retains the response
// to subscriptions/listen, and hands all bytes through unchanged to the SDK.
type listenRecorder struct {
	next    http.RoundTripper
	started chan listenStart
	results chan listenWire
}

func newListenRecorder(next http.RoundTripper) *listenRecorder {
	if next == nil {
		next = http.DefaultTransport
	}
	return &listenRecorder{
		next:    next,
		started: make(chan listenStart, 1),
		results: make(chan listenWire, 1),
	}
}

func (r *listenRecorder) RoundTrip(req *http.Request) (*http.Response, error) {
	isListen := false
	if req.Body != nil {
		body, err := io.ReadAll(req.Body)
		if err != nil {
			return nil, err
		}
		_ = req.Body.Close()
		req.Body = io.NopCloser(bytes.NewReader(body))
		var message struct {
			Method string `json:"method"`
		}
		isListen = json.Unmarshal(body, &message) == nil && message.Method == "subscriptions/listen"
	}

	resp, err := r.next.RoundTrip(req)
	if err != nil || !isListen || resp == nil || resp.Body == nil {
		return resp, err
	}
	select {
	case r.started <- listenStart{
		status:      resp.StatusCode,
		contentType: resp.Header.Get("Content-Type"),
	}:
	default:
	}
	resp.Body = &recordingBody{
		ReadCloser: resp.Body,
		record: func(body []byte) {
			select {
			case r.results <- listenWire{
				body: body,
			}:
			default:
			}
		},
	}
	return resp, nil
}

type recordingBody struct {
	io.ReadCloser
	mu     sync.Mutex
	body   bytes.Buffer
	once   sync.Once
	record func([]byte)
}

func (b *recordingBody) Read(p []byte) (int, error) {
	n, err := b.ReadCloser.Read(p)
	if n > 0 {
		b.mu.Lock()
		_, _ = b.body.Write(p[:n])
		b.mu.Unlock()
	}
	if err != nil {
		b.finish()
	}
	return n, err
}

func (b *recordingBody) Close() error {
	err := b.ReadCloser.Close()
	b.finish()
	return err
}

func (b *recordingBody) finish() {
	b.once.Do(func() {
		b.mu.Lock()
		body := append([]byte(nil), b.body.Bytes()...)
		b.mu.Unlock()
		b.record(body)
	})
}

// hasJSONRPCResult accepts either the JSON response form or the SSE response
// form. The server fixture intentionally uses the latter.
func hasJSONRPCResult(body []byte) bool {
	for _, candidate := range sseDataMessages(string(body)) {
		var message map[string]json.RawMessage
		if json.Unmarshal([]byte(candidate), &message) == nil && message["result"] != nil {
			return true
		}
	}
	return false
}

func sseDataMessages(body string) []string {
	body = strings.ReplaceAll(body, "\r\n", "\n")
	var messages []string
	for _, event := range strings.Split(body, "\n\n") {
		var data []string
		for _, line := range strings.Split(event, "\n") {
			if value, ok := strings.CutPrefix(line, "data:"); ok {
				messages = append(messages, strings.TrimSpace(value))
				continue
			}
			if value, ok := strings.CutPrefix(line, "data: "); ok {
				data = append(data, value)
			}
		}
		if len(data) > 0 {
			messages = append(messages, strings.Join(data, "\n"))
		}
	}
	// JSONResponse is not used by this fixture, but retaining this fallback
	// makes the observer accurate if an endpoint selects JSON response mode.
	if len(messages) == 0 && strings.TrimSpace(body) != "" {
		messages = append(messages, body)
	}
	return messages
}

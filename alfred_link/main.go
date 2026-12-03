// alfred-link: ALFRED Link L1 (LINK2-001, owner decision 2026-12-03). Phone access from anywhere without a Tailscale app.
//
// An embedded Tailscale node (tsnet, BSD-3-Clause) listens only through Funnel on :443. Funnel relays pass TLS through
// by SNI, so TLS ends here, on this PC. An edge filter lets through only the phone paths and proxies them to ALFRED on
// 127.0.0.1 with a per-boot secret. Nothing listens on the tailnet or the home network. Build with -tags
// ts_omit_logtail and run with TS_NO_LOGS_NO_SUPPORT=true so nothing is uploaded to log.tailscale.com.
//
// Environment, set by ALFRED's launcher:
//
//	ALFRED_LINK_DIR          private state folder (owner-only, excluded from backups)
//	ALFRED_LINK_HOSTNAME     alfred-xxxx
//	ALFRED_LINK_UPSTREAM     http://127.0.0.1:<port>
//	ALFRED_LINK_TOKEN        bearer token for the local control port
//	ALFRED_LINK_EDGE_SECRET  per-boot secret Django checks on every proxied request
package main

import (
	"context"
	"crypto/subtle"
	"crypto/tls"
	"encoding/json"
	"errors"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"sync"
	"time"

	"tailscale.com/feature/buildfeatures"
	"tailscale.com/ipn"
	"tailscale.com/tsnet"
)

type status struct {
	mu          sync.Mutex
	State       string `json:"state"`
	AuthURL     string `json:"auth_url"`
	Address     string `json:"address"`
	Funnel      bool   `json:"funnel"`
	FunnelError string `json:"funnel_error"`
	LogUpload   bool   `json:"log_upload"`
}

func (s *status) set(update func(*status)) {
	s.mu.Lock()
	defer s.mu.Unlock()
	update(s)
}

func (s *status) snapshot() map[string]any {
	s.mu.Lock()
	defer s.mu.Unlock()
	return map[string]any{"state": s.State, "auth_url": s.AuthURL, "address": s.Address, "funnel": s.Funnel,
		"funnel_error": s.FunnelError, "log_upload": s.LogUpload}
}

func need(name string) string {
	value := os.Getenv(name)
	if value == "" {
		log.Fatalf("%s is not set", name)
	}
	return value
}

func main() {
	log.SetFlags(0)
	dir, upstreamText := need("ALFRED_LINK_DIR"), need("ALFRED_LINK_UPSTREAM")
	token, secret, hostname := need("ALFRED_LINK_TOKEN"), need("ALFRED_LINK_EDGE_SECRET"), need("ALFRED_LINK_HOSTNAME")
	upstream, err := url.Parse(upstreamText)
	if err != nil || upstream.Hostname() != "127.0.0.1" {
		log.Fatal("ALFRED_LINK_UPSTREAM must be http://127.0.0.1:<port>")
	}
	if logUpload() {
		log.Fatal("built without -tags ts_omit_logtail; refusing to run")
	}
	if os.Getenv("TS_NO_LOGS_NO_SUPPORT") != "true" {
		log.Fatal("TS_NO_LOGS_NO_SUPPORT=true is required")
	}

	state := &status{State: "Starting", LogUpload: logUpload()}
	server := &tsnet.Server{Dir: filepath.Join(dir, "tsnet"), Hostname: hostname,
		Logf: func(string, ...any) {}, UserLogf: func(string, ...any) {}} // no Tailscale logs on disk or screen
	if err := server.Start(); err != nil {
		log.Fatalf("Tailscale did not start: %v", err)
	}
	ctx, stop := context.WithCancel(context.Background())
	defer stop()

	control, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		log.Fatal(err)
	}
	if err := writeControl(dir, control.Addr().(*net.TCPAddr).Port); err != nil {
		log.Fatal(err)
	}
	go watch(ctx, server, state)
	go funnel(ctx, server, state, NewEdge(upstream, secret))
	controlServer := &http.Server{Handler: controlHandler(token, state, server, stop), ReadHeaderTimeout: 5 * time.Second}
	go controlServer.Serve(control)
	<-ctx.Done()
	controlServer.Close()
	server.Close() // the Funnel address stops answering here
}

// logUpload is false only when this binary was built with ts_omit_logtail, which removes the uploader entirely.
func logUpload() bool { return buildfeatures.HasLogTail }

func writeControl(dir string, port int) error {
	data, _ := json.Marshal(map[string]int{"port": port, "pid": os.Getpid()})
	temporary := filepath.Join(dir, "control.json.tmp")
	if err := os.WriteFile(temporary, data, 0o600); err != nil {
		return err
	}
	return os.Rename(temporary, filepath.Join(dir, "control.json"))
}

// watch keeps the status current: signed in or not, the sign-in link, and the public address.
func watch(ctx context.Context, server *tsnet.Server, state *status) {
	client, err := server.LocalClient()
	if err != nil {
		state.set(func(s *status) { s.State = "Error" })
		return
	}
	for ctx.Err() == nil {
		if st, err := client.StatusWithoutPeers(ctx); err == nil {
			address := ""
			if st.BackendState == ipn.Running.String() && len(st.CertDomains) > 0 {
				address = "https://" + st.CertDomains[0] + "/"
			}
			state.set(func(s *status) { s.State, s.AuthURL, s.Address = st.BackendState, st.AuthURL, address })
		}
		select {
		case <-ctx.Done():
		case <-time.After(2 * time.Second):
		}
	}
}

// funnel opens the Funnel-only listener once the owner has signed in and allowed Funnel, retrying until then.
func funnel(ctx context.Context, server *tsnet.Server, state *status, edge *Edge) {
	for ctx.Err() == nil {
		listener, err := server.ListenFunnel("tcp", ":443", tsnet.FunnelOnly())
		if err != nil {
			state.set(func(s *status) { s.Funnel, s.FunnelError = false, err.Error() })
			select {
			case <-ctx.Done():
				return
			case <-time.After(15 * time.Second):
				continue
			}
		}
		state.set(func(s *status) { s.Funnel, s.FunnelError = true, "" })
		public := &http.Server{Handler: edge, ReadHeaderTimeout: 10 * time.Second, ReadTimeout: 60 * time.Second,
			WriteTimeout: 120 * time.Second, IdleTimeout: 60 * time.Second, MaxHeaderBytes: 32 << 10,
			ConnContext: withClient, ErrorLog: log.New(discard{}, "", 0)}
		go func() { <-ctx.Done(); public.Close() }()
		err = public.Serve(listener)
		state.set(func(s *status) { s.Funnel = false })
		if errors.Is(err, http.ErrServerClosed) {
			return
		}
	}
}

type discard struct{}

func (discard) Write(p []byte) (int, error) { return len(p), nil }

// withClient records the internet client's address, which Funnel passes in ipn.FunnelConn.Src (not the relay's).
func withClient(ctx context.Context, conn net.Conn) context.Context {
	if secure, ok := conn.(*tls.Conn); ok {
		conn = secure.NetConn()
	}
	if inner, ok := conn.(interface{ NetConn() net.Conn }); ok { // tsnet's cleanup wrapper, if any
		if funnelConn, ok := inner.NetConn().(*ipn.FunnelConn); ok {
			return context.WithValue(ctx, clientKey{}, funnelConn.Src.Addr().String())
		}
	}
	if funnelConn, ok := conn.(*ipn.FunnelConn); ok {
		return context.WithValue(ctx, clientKey{}, funnelConn.Src.Addr().String())
	}
	return ctx // unknown: the edge treats the request as one anonymous client
}

func controlHandler(token string, state *status, server *tsnet.Server, stop context.CancelFunc) http.Handler {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /status", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		json.NewEncoder(w).Encode(state.snapshot())
	})
	mux.HandleFunc("POST /stop", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusAccepted)
		go stop()
	})
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		given := r.Header.Get("Authorization")
		if subtle.ConstantTimeCompare([]byte(given), []byte("Bearer "+token)) != 1 {
			http.Error(w, "forbidden", http.StatusForbidden)
			return
		}
		mux.ServeHTTP(w, r)
	})
}

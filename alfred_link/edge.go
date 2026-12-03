package main

import (
	"net/http"
	"net/http/httputil"
	"net/url"
	"path"
	"strings"
	"sync"
	"time"
)

type clientKey struct{}

// Routes the internet may reach, with the most a request body may carry. Everything else is 404 at the edge.
var routes = []struct {
	prefix string
	exact  bool
	limit  int64
}{
	{"/m/", false, 64 << 10},           // phone web app shell, manifest, service worker
	{"/api/m/", false, 4<<20 + 64<<10}, // mobile API; uploads come in 4 MB chunks (L4)
	{"/pair/", false, 64 << 10},        // QR + passkey pairing (L2)
}

// Phone chat (LINK2-006): a local answer may take minutes, longer than the public server's 120 s write timeout.
const chatAnswerTime = 15 * time.Minute

const (
	ratePerSecond  = 2.0
	rateBurst      = 40.0
	failureLimit   = 20
	failureWindow  = 5 * time.Minute
	blockFor       = 15 * time.Minute
	forgetAfter    = 30 * time.Minute
	maxTrackedPeer = 10000
)

type peer struct {
	tokens       float64
	last         time.Time
	failures     []time.Time
	blockedUntil time.Time
}

// Edge filters every internet request before it reaches ALFRED, then proxies it to 127.0.0.1.
type Edge struct {
	proxy *httputil.ReverseProxy
	mu    sync.Mutex
	peers map[string]*peer
	now   func() time.Time
}

func NewEdge(upstream *url.URL, secret string) *Edge {
	edge := &Edge{peers: map[string]*peer{}, now: time.Now}
	edge.proxy = &httputil.ReverseProxy{
		Rewrite: func(pr *httputil.ProxyRequest) {
			pr.SetURL(upstream) // the Host header becomes 127.0.0.1:<port>
			for name := range pr.Out.Header {
				lower := strings.ToLower(name)
				if strings.HasPrefix(lower, "x-alfred-") || strings.HasPrefix(lower, "tailscale-") ||
					strings.HasPrefix(lower, "x-forwarded-") || lower == "forwarded" {
					pr.Out.Header.Del(name) // never trust identity headers from outside
				}
			}
			pr.Out.Header.Set("X-Alfred-Edge", "funnel")
			pr.Out.Header.Set("X-Alfred-Edge-Secret", secret)
			pr.Out.Header.Set("X-Alfred-Client-IP", client(pr.In))
			pr.Out.Header.Set("X-Alfred-Edge-Host", pr.In.Host)
		},
		ModifyResponse: func(response *http.Response) error {
			if response.StatusCode == http.StatusUnauthorized || response.StatusCode == http.StatusForbidden {
				edge.fail(client(response.Request))
			}
			return nil
		},
		ErrorHandler: func(w http.ResponseWriter, r *http.Request, err error) {
			http.Error(w, "ALFRED is not answering right now.", http.StatusBadGateway)
		},
		ErrorLog: nil,
	}
	return edge
}

func client(r *http.Request) string {
	if value, ok := r.Context().Value(clientKey{}).(string); ok && value != "" {
		return value
	}
	return "unknown"
}

// route returns the body limit for an allowed, canonical path, or false.
func route(r *http.Request) (int64, bool) {
	p := r.URL.Path
	if r.URL.RawPath != "" || strings.ContainsAny(p, "\\\x00") || !strings.HasPrefix(p, "/") {
		return 0, false // encoded slashes, backslashes and the like never reach ALFRED
	}
	clean := path.Clean(p)
	if strings.HasSuffix(p, "/") && clean != "/" {
		clean += "/"
	}
	if clean != p {
		return 0, false // "/m/../settings/" and friends
	}
	for _, allowed := range routes {
		if (allowed.exact && p == allowed.prefix) || (!allowed.exact && strings.HasPrefix(p, allowed.prefix)) {
			return allowed.limit, true
		}
	}
	return 0, false
}

func (e *Edge) peer(key string) *peer {
	now := e.now()
	if len(e.peers) >= maxTrackedPeer {
		for name, known := range e.peers {
			if now.Sub(known.last) > forgetAfter && now.After(known.blockedUntil) {
				delete(e.peers, name)
			}
		}
		if len(e.peers) >= maxTrackedPeer {
			e.peers = map[string]*peer{} // shortcut: under a flood of distinct addresses limits restart, upgrade if seen
		}
	}
	found, ok := e.peers[key]
	if !ok {
		found = &peer{tokens: rateBurst, last: now}
		e.peers[key] = found
	}
	return found
}

// allow spends one token; false when the client is over its rate or blocked after a burst of failures.
func (e *Edge) allow(key string) bool {
	e.mu.Lock()
	defer e.mu.Unlock()
	found, now := e.peer(key), e.now()
	if now.Before(found.blockedUntil) {
		return false
	}
	found.tokens = min(rateBurst, found.tokens+now.Sub(found.last).Seconds()*ratePerSecond)
	found.last = now
	if found.tokens < 1 {
		return false
	}
	found.tokens--
	return true
}

func (e *Edge) fail(key string) {
	e.mu.Lock()
	defer e.mu.Unlock()
	found, now := e.peer(key), e.now()
	recent := found.failures[:0]
	for _, at := range found.failures {
		if now.Sub(at) < failureWindow {
			recent = append(recent, at)
		}
	}
	found.failures = append(recent, now)
	if len(found.failures) >= failureLimit {
		found.blockedUntil, found.failures = now.Add(blockFor), nil
	}
}

func (e *Edge) ServeHTTP(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Strict-Transport-Security", "max-age=31536000")
	w.Header().Set("X-Content-Type-Options", "nosniff")
	key := client(r)
	if !e.allow(key) {
		http.Error(w, "Too many requests. Try again later.", http.StatusTooManyRequests)
		return
	}
	limit, ok := route(r)
	if !ok {
		e.fail(key)
		http.NotFound(w, r)
		return
	}
	if r.Method != http.MethodGet && r.Method != http.MethodHead && r.Method != http.MethodPost {
		e.fail(key)
		http.Error(w, "Method not allowed.", http.StatusMethodNotAllowed)
		return
	}
	if r.ContentLength > limit { // a chunked body is cut at the same limit by MaxBytesReader below
		e.fail(key)
		http.Error(w, "That request is too large.", http.StatusRequestEntityTooLarge)
		return
	}
	r.Body = http.MaxBytesReader(w, r.Body, limit)
	if r.URL.Path == "/api/m/chat/" {
		_ = http.NewResponseController(w).SetWriteDeadline(time.Now().Add(chatAnswerTime))
	}
	e.proxy.ServeHTTP(w, r)
}

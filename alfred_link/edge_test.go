package main

import (
	"context"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"
	"time"
)

type seen struct {
	path, host string
	header     http.Header
	body       string
}

func setup(t *testing.T, status int) (*Edge, *seen) {
	got := &seen{}
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		body, _ := io.ReadAll(r.Body)
		*got = seen{r.URL.Path, r.Host, r.Header.Clone(), string(body)}
		w.WriteHeader(status)
	}))
	t.Cleanup(upstream.Close)
	address, _ := url.Parse(upstream.URL)
	return NewEdge(address, "per-boot-secret"), got
}

func call(edge *Edge, method, target, from string, body string, headers map[string]string) *httptest.ResponseRecorder {
	request := httptest.NewRequest(method, target, strings.NewReader(body))
	request.Host = "alfred-ab12.example.ts.net"
	for name, value := range headers {
		request.Header.Set(name, value)
	}
	request = request.WithContext(context.WithValue(request.Context(), clientKey{}, from))
	recorder := httptest.NewRecorder()
	edge.ServeHTTP(recorder, request)
	return recorder
}

func TestOnlyPhonePathsReachALFRED(t *testing.T) {
	edge, got := setup(t, 200)
	for _, target := range []string{"/m/", "/m/sw.js", "/api/m/today", "/pair/abc"} {
		if code := call(edge, "GET", target, "203.0.113.1", "", nil).Code; code != 200 {
			t.Fatalf("%s: %d", target, code)
		}
	}
	for _, target := range []string{"/", "/admin/", "/settings/", "/api/settings/whatsapp/", "/static/js/x.js", "/m", "/m/../settings/",
		"/m/%2e%2e/settings/", "/m/a%2Fb", "/webhooks/whatsapp", "/webhooks/whatsapp/", "/mobile/", "/m//settings"} {  // WhatsApp descoped 2026-12-03
		got.path = ""
		if code := call(edge, "GET", target, "203.0.113.2", "", nil).Code; code != 404 || got.path != "" {
			t.Fatalf("%s reached ALFRED or was not 404: %d %q", target, code, got.path)
		}
	}
}

func TestMethodsSizesAndHeaders(t *testing.T) {
	edge, got := setup(t, 200)
	for _, method := range []string{"PUT", "DELETE", "PATCH", "OPTIONS", "TRACE"} {
		if code := call(edge, method, "/api/m/today", "203.0.113.3", "", nil).Code; code != 405 {
			t.Fatalf("%s: %d", method, code)
		}
	}
	if code := call(edge, "POST", "/pair/abc", "203.0.113.4", strings.Repeat("x", 65<<10), nil).Code; code != 413 {
		t.Fatalf("oversized pairing body: %d", code)
	}
	call(edge, "POST", "/api/m/note", "203.0.113.5", "hello", map[string]string{
		"X-Alfred-Edge-Secret": "forged", "X-Alfred-Client-IP": "127.0.0.1", "Tailscale-User-Login": "owner@example.com",
		"X-Forwarded-For": "127.0.0.1"})
	if got.header.Get("X-Alfred-Edge-Secret") != "per-boot-secret" || got.header.Get("X-Alfred-Client-IP") != "203.0.113.5" ||
		got.header.Get("Tailscale-User-Login") != "" || got.header.Get("X-Forwarded-For") != "" || got.header.Get("X-Alfred-Edge") != "funnel" {
		t.Fatalf("headers not rewritten: %v", got.header)
	}
	if got.body != "hello" || !strings.HasPrefix(got.host, "127.0.0.1:") || got.header.Get("X-Alfred-Edge-Host") != "alfred-ab12.example.ts.net" {
		t.Fatalf("proxy: %+v", got)
	}
}

func TestRateLimitAndFailureBurstBlock(t *testing.T) {
	edge, _ := setup(t, 200)
	now := time.Date(2026, 12, 3, 12, 0, 0, 0, time.UTC)
	edge.now = func() time.Time { return now }
	allowed := 0
	for range 100 {
		if call(edge, "GET", "/m/", "198.51.100.1", "", nil).Code == 200 {
			allowed++
		}
	}
	if allowed != int(rateBurst) {
		t.Fatalf("burst allowed %d", allowed)
	}
	now = now.Add(5 * time.Second)
	if call(edge, "GET", "/m/", "198.51.100.1", "", nil).Code != 200 || call(edge, "GET", "/m/", "198.51.100.9", "", nil).Code != 200 {
		t.Fatal("tokens did not refill, or one client blocked another")
	}
	locked, _ := setup(t, 401)
	locked.now = func() time.Time { return now }
	for range failureLimit {
		call(locked, "POST", "/pair/x", "198.51.100.2", "", nil)
		now = now.Add(time.Second)
	}
	if code := call(locked, "GET", "/m/", "198.51.100.2", "", nil).Code; code != 429 {
		t.Fatalf("not blocked after failures: %d", code)
	}
	now = now.Add(blockFor + time.Second)
	if code := call(locked, "GET", "/m/", "198.51.100.2", "", nil).Code; code != 401 {
		t.Fatalf("block did not end: %d", code)
	}
}

func TestControlPortNeedsTheToken(t *testing.T) {
	state := &status{State: "NeedsLogin", AuthURL: "https://login.tailscale.com/a/synthetic"}
	stopped := make(chan struct{})
	handler := controlHandler("control-token", state, nil, func() { close(stopped) })
	for _, auth := range []string{"", "Bearer wrong", "control-token"} {
		recorder := httptest.NewRecorder()
		request := httptest.NewRequest("GET", "/status", nil)
		request.Header.Set("Authorization", auth)
		handler.ServeHTTP(recorder, request)
		if recorder.Code != 403 {
			t.Fatalf("%q: %d", auth, recorder.Code)
		}
	}
	recorder := httptest.NewRecorder()
	request := httptest.NewRequest("GET", "/status", nil)
	request.Header.Set("Authorization", "Bearer control-token")
	handler.ServeHTTP(recorder, request)
	if recorder.Code != 200 || !strings.Contains(recorder.Body.String(), "login.tailscale.com/a/synthetic") {
		t.Fatalf("status: %d %s", recorder.Code, recorder.Body.String())
	}
	request = httptest.NewRequest("POST", "/stop", nil)
	request.Header.Set("Authorization", "Bearer control-token")
	handler.ServeHTTP(httptest.NewRecorder(), request)
	select {
	case <-stopped:
	case <-time.After(time.Second):
		t.Fatal("stop did not stop")
	}
}

func TestPhoneChatOutlivesTheServerWriteTimeout(t *testing.T) {
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		time.Sleep(300 * time.Millisecond) // a stand-in for a slow local answer
		io.WriteString(w, `{"answer":"done"}`)
	}))
	t.Cleanup(upstream.Close)
	address, _ := url.Parse(upstream.URL)
	edge := NewEdge(address, "per-boot-secret")
	front := httptest.NewUnstartedServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		edge.ServeHTTP(w, r.WithContext(context.WithValue(r.Context(), clientKey{}, "203.0.113.7")))
	}))
	front.Config.WriteTimeout = 100 * time.Millisecond
	front.Start()
	t.Cleanup(front.Close)
	for target, whole := range map[string]bool{"/api/m/chat/": true, "/api/m/home/": false} {
		got := ""
		response, err := http.Post(front.URL+target, "application/json", strings.NewReader("{}"))
		if err == nil {
			body, _ := io.ReadAll(response.Body)
			response.Body.Close()
			got = string(body)
		}
		if (got == `{"answer":"done"}`) != whole {
			t.Fatalf("%s: got %q, error %v", target, got, err)
		}
	}
}

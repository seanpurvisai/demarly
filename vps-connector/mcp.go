package main

import (
	"bufio"
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"
)

type mcpProxy struct {
	url     string
	bearer  string
	session string
	version string
	client  *http.Client
}

func newMCP(c config) *mcpProxy {
	return &mcpProxy{url: c.Origin + c.MCPURL, bearer: c.MCP, client: client(90 * time.Second)}
}

func (p *mcpProxy) post(body []byte) ([]byte, error) {
	req, err := http.NewRequest(http.MethodPost, p.url, bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.Header.Set("Authorization", "Bearer "+p.bearer)
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	if p.session != "" {
		req.Header.Set("Mcp-Session-Id", p.session)
	}
	if p.version != "" {
		req.Header.Set("MCP-Protocol-Version", p.version)
	}
	resp, err := p.client.Do(req)
	if err != nil {
		return nil, errors.New("could not reach Demarly MCP")
	}
	defer resp.Body.Close()
	if resp.StatusCode >= 300 {
		return nil, fmt.Errorf("Demarly MCP rejected the request (HTTP %d)", resp.StatusCode)
	}
	if id := resp.Header.Get("Mcp-Session-Id"); id != "" {
		p.session = id
	}
	if resp.StatusCode == http.StatusAccepted || resp.StatusCode == http.StatusNoContent {
		return nil, nil
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, 8<<20))
	if err != nil {
		return nil, errors.New("could not read the Demarly MCP response")
	}
	if !json.Valid(data) {
		return nil, errors.New("Demarly MCP requires a JSON response")
	}
	var response struct {
		Result struct {
			Version string `json:"protocolVersion"`
		} `json:"result"`
	}
	if json.Unmarshal(data, &response) == nil && response.Result.Version != "" {
		p.version = response.Result.Version
	}
	return data, nil
}

func mcpRegister(c config) (string, error) {
	proxy := newMCP(c)
	init := `{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"demarly-vps","version":"0.1.0"}}}`
	if _, err := proxy.post([]byte(init)); err != nil {
		return "", err
	}
	if _, err := proxy.post([]byte(`{"jsonrpc":"2.0","method":"notifications/initialized"}`)); err != nil {
		return "", err
	}
	body, err := proxy.post([]byte(`{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"demarly_register","arguments":{}}}`))
	if err != nil {
		return "", err
	}
	var result struct {
		Result struct {
			IsError    bool `json:"isError"`
			Structured struct {
				Agent string `json:"agent_public_id"`
			} `json:"structuredContent"`
		} `json:"result"`
	}
	if json.Unmarshal(body, &result) != nil || result.Result.IsError || result.Result.Structured.Agent == "" {
		return "", errors.New("Demarly MCP registration failed")
	}
	return result.Result.Structured.Agent, nil
}

func serveStdio(c config) error {
	proxy := newMCP(c)
	input := bufio.NewScanner(os.Stdin)
	input.Buffer(make([]byte, 4096), 8<<20)
	for input.Scan() {
		line := input.Bytes()
		var request struct {
			ID json.RawMessage `json:"id"`
		}
		if json.Unmarshal(line, &request) != nil {
			return errors.New("invalid MCP request")
		}
		reply, err := proxy.post(line)
		if err != nil {
			if len(request.ID) == 0 {
				continue
			}
			reply, _ = json.Marshal(map[string]any{
				"jsonrpc": "2.0", "id": request.ID,
				"error": map[string]any{"code": -32603, "message": err.Error()},
			})
		}
		if len(reply) > 0 {
			var compact bytes.Buffer
			if err := json.Compact(&compact, reply); err != nil {
				return err
			}
			if _, err := fmt.Fprintln(os.Stdout, compact.String()); err != nil {
				return err
			}
		}
	}
	return input.Err()
}

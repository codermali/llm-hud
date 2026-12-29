package main

import (
	"bufio"
	"encoding/json"
	"io"
	"slices"

	"github.com/codermali/llm-hud/v2/internal/integration"
	"github.com/codermali/llm-hud/v2/internal/values"
)

const (
	resourceURI = "ui://llm-hud/codex"
	stateKey    = "com.openai/codex-statusline-state"
	maxLine     = 1 << 20
)

func rpcError(id any, code int, msg string) obj {
	return obj{"jsonrpc": "2.0", "id": id, "error": obj{"code": code, "message": msg}}
}
func reply(msg obj) obj {
	id, hasID := msg["id"]
	method := values.Text(msg["method"])
	_, numeric := values.Int(id)
	_, str := id.(string)
	if msg["jsonrpc"] != "2.0" || method == "" || hasID && !numeric && !str {
		return rpcError(nil, -32600, "Invalid request")
	}
	if !hasID {
		return nil
	}
	params := values.Map(msg["params"])
	if _, exists := msg["params"]; exists && params == nil {
		return rpcError(id, -32602, "Invalid params")
	}
	var result any
	switch method {
	case "initialize":
		protocols := []string{"2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"}
		protocol := values.Text(params["protocolVersion"])
		if !slices.Contains(protocols, protocol) {
			protocol = protocols[0]
		}
		result = obj{"protocolVersion": protocol, "serverInfo": obj{"name": "llm-hud", "version": version}, "capabilities": obj{"tools": obj{}, "resources": obj{}}}
	case "ping":
		result = obj{}
	case "tools/list":
		tool := obj{
			"name": integration.StatusTool, "title": "LLM HUD", "description": "Show model, workspace, context and available quotas in the Codex footer.",
			"inputSchema": obj{"type": "object", "properties": obj{}, "additionalProperties": false},
			"annotations": obj{"readOnlyHint": true},
			"_meta":       obj{"openai/ui": obj{"entrypoints": []obj{{"type": "statusline", "resourceUri": resourceURI}}}},
		}
		result = obj{"tools": []obj{tool}}
	case "tools/call":
		args, ok := params["arguments"]
		if params["name"] != integration.StatusTool || (ok && (values.Map(args) == nil || len(values.Map(args)) != 0)) {
			return rpcError(id, -32602, "Invalid params")
		}
		result = obj{"content": []obj{{"type": "text", "text": "Select LLM HUD in /statusline."}}}
	case "resources/list":
		result = obj{"resources": []obj{{"uri": resourceURI, "name": "LLM HUD", "mimeType": "application/json"}}}
	case "resources/templates/list":
		result = obj{"resourceTemplates": []any{}}
	case "resources/read":
		meta := values.Map(params["_meta"])
		if _, ok := params["_meta"]; params["uri"] != resourceURI || ok && meta == nil {
			return rpcError(id, -32602, "Invalid params")
		}
		st, _ := styles("")
		tree := renderer(st, "codex", true).Tree(values.Map(meta[stateKey]))
		data, err := json.Marshal(tree)
		if err != nil {
			return rpcError(id, -32602, "Invalid params")
		}
		result = obj{"contents": []obj{{"uri": resourceURI, "mimeType": "application/json", "text": string(data)}}}
	default:
		return rpcError(id, -32601, "Method not found")
	}
	return obj{"jsonrpc": "2.0", "id": id, "result": result}
}
func serve(in io.Reader, out io.Writer) error {
	reader := bufio.NewReaderSize(in, maxLine+1)
	enc := json.NewEncoder(out)
	for {
		line, e := reader.ReadSlice('\n')
		if len(line) == 0 && e == io.EOF {
			return nil
		}
		var response obj
		if len(line) > maxLine {
			for e == bufio.ErrBufferFull {
				_, e = reader.ReadSlice('\n')
			}
			response = rpcError(nil, -32700, "Parse error")
		} else if msg, err := values.Decode(line); err != nil {
			if json.Valid(line) {
				response = rpcError(nil, -32600, "Invalid request")
			} else {
				response = rpcError(nil, -32700, "Parse error")
			}
		} else {
			response = reply(msg)
		}
		if response != nil {
			if err := enc.Encode(response); err != nil {
				return err
			}
		}
		if e == io.EOF {
			return nil
		}
		if e != nil {
			return e
		}
	}
}

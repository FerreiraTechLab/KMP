package.path = "KMP/game/?.lua;" .. package.path
local Json = require("json")
local Rpc = require("aria2_rpc")

local original = {text = "Olá \"mundo\"", list = {1, true, "x"}}
assert(Json.encode(Json.array()) == "[]")
local decoded = assert(Json.decode(Json.encode(original)))
assert(decoded.text == original.text and decoded.list[2] == true)
assert(Json.decode('{"x":"\\u00e1"}').x == "á")
assert(Json.decode('{"x":') == nil)

-- Transporte trocável: o pedido chega inteiro, com o token, só ao transporte.
local seenEndpoint, seenRequest
local call = Rpc.new("http://127.0.0.1:6800/jsonrpc", "abcdef012345", function(endpoint, request)
    seenEndpoint, seenRequest = endpoint, request
    return '{"jsonrpc":"2.0","id":"kmp","result":"1234"}'
end)
assert(call("aria2.addUri", {{"magnet:?xt=urn:btih:abc&dn=foo'bar"}}) == "1234")
assert(seenEndpoint == "http://127.0.0.1:6800/jsonrpc")
assert(Json.decode(seenRequest).params[1] == "token:abcdef012345")
assert(call("bad.method", {}) == nil)
local silent = Rpc.new("http://127.0.0.1:6800/jsonrpc", "abcdef012345", function() return "" end)
local result, message = silent("aria2.tellStatus", {"1"})
assert(result == nil and message:find("não respondeu", 1, true), "corpo vazio indica daemon sem resposta")

-- Sem LuaSocket, o curl lê o pedido de um arquivo: o token não aparece na linha de comando.
local command, fileContent, filePath
local viaCurl = Rpc.new("http://127.0.0.1:6800/jsonrpc", "abcdef012345", Rpc.curlTransport(function(value)
    command = value
    filePath = value:match("%-%-data%-binary @'([^']+)'")
    local handle = assert(io.open(filePath, "rb"))
    fileContent = handle:read("*a")
    handle:close()
    return '{"jsonrpc":"2.0","id":"kmp","result":"OK"}'
end))
assert(viaCurl("aria2.tellActive", {}) == "OK")
assert(command:find("curl --noproxy", 1, true) and not command:find("abcdef012345", 1, true))
assert(fileContent:find("token:abcdef012345", 1, true))
assert(io.open(filePath, "rb") == nil, "o arquivo do pedido é apagado")

print("aria2 RPC tests: ok")

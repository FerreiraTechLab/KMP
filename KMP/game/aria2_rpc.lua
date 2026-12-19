local Json = require("json")
local Rpc = {}

local TIMEOUT_MESSAGE = "kmp-torrentd não respondeu em 15 s (parado ou ocupado)"

local function shellQuote(value)
    return "'" .. tostring(value):gsub("'", "'\\''") .. "'"
end

-- O pedido leva o token do RPC. Nada dele pode ir na linha de comando de um processo,
-- que qualquer programa do console lê com ps; por isso o padrão é o LuaSocket que vem
-- dentro do LÖVE, sem processo nenhum.
function Rpc.socketTransport()
    local okHttp, http = pcall(require, "socket.http")
    local okLtn, ltn12 = pcall(require, "ltn12")
    if not okHttp or not okLtn or type(http) ~= "table" or type(ltn12) ~= "table" then
        return nil
    end
    return function(endpoint, request)
        local chunks = {}
        -- Num console com o cartão ocupado, uma resposta legítima chegou a levar 2,7 s; 15 s
        -- separam o daemon ocupado do daemon parado.
        http.TIMEOUT = 15
        local ok, err = http.request({
            url = endpoint, method = "POST",
            headers = {["content-type"] = "application/json",
                       ["content-length"] = tostring(#request)},
            source = ltn12.source.string(request),
            sink = ltn12.sink.table(chunks),
        })
        if not ok then return nil, TIMEOUT_MESSAGE .. ": " .. tostring(err) end
        return table.concat(chunks)
    end
end

-- Sem LuaSocket: curl lendo o corpo de um arquivo temporário. O os.tmpname do Lua usa
-- mkstemp, que cria o arquivo só com permissão para o dono.
function Rpc.curlTransport(runner)
    runner = runner or function(command)
        local handle = io.popen(command, "r")
        if not handle then return nil, "curl indisponível" end
        local body = handle:read("*a")
        handle:close()
        return body
    end
    return function(endpoint, request)
        local path = os.tmpname()
        local file = path and io.open(path, "wb")
        if not file then return nil, "não foi possível preparar o pedido RPC" end
        file:write(request)
        file:close()
        local command = "curl --noproxy '*' --connect-timeout 2 --max-time 15 --silent --show-error " ..
            "--header 'Content-Type: application/json' --data-binary @" .. shellQuote(path) ..
            " " .. shellQuote(endpoint) .. " 2>/dev/null"
        local body, err = runner(command)
        os.remove(path)
        return body, err
    end
end

function Rpc.new(endpoint, secret, transport)
    assert(type(endpoint) == "string" and endpoint:match("^http://127%.0%.0%.1:%d+/jsonrpc$"), "RPC local inválido")
    assert(type(secret) == "string" and secret:match("^[0-9a-f]+$"), "segredo RPC inválido")
    transport = transport or Rpc.socketTransport() or Rpc.curlTransport()
    return function(method, params)
        if type(method) ~= "string" or
           not (method:match("^aria2%.[%a]+$") or method:match("^kmp%.[%a]+$")) then
            return nil, "método RPC inválido"
        end
        local arguments = {"token:" .. secret}
        for _, parameter in ipairs(params or {}) do arguments[#arguments + 1] = parameter end
        local request = Json.encode({jsonrpc = "2.0", id = "kmp", method = method, params = arguments})
        local body, err = transport(endpoint, request)
        if not body then return nil, err end
        -- No LuaJIT, close() do popen não devolve o código do curl: uma falha de conexão
        -- ou o tempo esgotado chegam aqui como corpo vazio.
        if not body:match("%S") then return nil, TIMEOUT_MESSAGE end
        local decoded, decodeError = Json.decode(body)
        if not decoded then return nil, "resposta RPC inválida: " .. tostring(decodeError) end
        if decoded.error then return nil, tostring(decoded.error.message or "erro no aria2c") end
        if decoded.id ~= "kmp" then return nil, "resposta RPC inesperada" end
        return decoded.result
    end
end

return Rpc

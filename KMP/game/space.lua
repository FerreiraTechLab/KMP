-- Espaço livre no cartão: quanto um port precisa e quanto o cartão tem.
--
-- O catálogo só traz o tamanho do ZIP, não o do port instalado. A conta reserva o ZIP
-- inteiro (ele fica no cartão depois da instalação, para semear), mais duas vezes o
-- tamanho dele para a extração e uma folga fixa. O instalador confere de novo com o
-- tamanho real, já com o ZIP baixado.
local Space = {}

Space.MARGIN_BYTES = 64 * 1024 * 1024
Space.INSTALL_FACTOR = 2

local function quote(value) return "'" .. tostring(value):gsub("'", "'\\''") .. "'" end

-- Lê a coluna "Available" (em KiB) da última linha de `df -Pk`.
function Space.parseDf(output)
    local last
    for line in tostring(output or ""):gmatch("[^\n]+") do
        if line:match("%S") then last = line end
    end
    local available = tonumber((last or ""):match("^%S+%s+%d+%s+%d+%s+(%d+)"))
    return available and available * 1024 or nil
end

-- Soma o `du -sk` em bytes; nil se o caminho não existir ou não puder ser lido.
function Space.parseDu(output)
    local used = tonumber(tostring(output or ""):match("^%s*(%d+)"))
    return used and used * 1024 or nil
end

-- Espaço livre no sistema de arquivos de `path`, ou nil se o cartão não responder.
function Space.free(path, popen)
    popen = popen or io.popen
    local process = popen("df -Pk " .. quote(path) .. " 2>/dev/null")
    if not process then return nil end
    local output = process:read("*a")
    process:close()
    return Space.parseDf(output)
end

-- Bytes já gravados em `path` (download retomado), ou 0.
function Space.used(path, popen)
    popen = popen or io.popen
    local process = popen("du -sk " .. quote(path) .. " 2>/dev/null")
    if not process then return 0 end
    local output = process:read("*a")
    process:close()
    return Space.parseDu(output) or 0
end

-- Quanto falta reservar para baixar e instalar um ZIP de `sizeBytes`, descontando o
-- que um download anterior já deixou no cartão.
function Space.required(sizeBytes, alreadyBytes)
    sizeBytes = math.max(0, tonumber(sizeBytes) or 0)
    local remaining = math.max(0, sizeBytes - math.max(0, tonumber(alreadyBytes) or 0))
    return remaining + sizeBytes * Space.INSTALL_FACTOR + Space.MARGIN_BYTES
end

-- "350 MB", "1,2 GB": arredondado para cima, para não prometer espaço que não há.
function Space.format(bytes)
    bytes = math.max(0, tonumber(bytes) or 0)
    local gib = 1024 * 1024 * 1024
    if bytes >= gib then
        local tenths = math.ceil(bytes * 10 / gib)
        return (string.format("%d,%d GB", math.floor(tenths / 10), tenths % 10))
    end
    return string.format("%d MB", math.ceil(bytes / (1024 * 1024)))
end

-- Confere o destino. Devolve nil se couber; senão, a mensagem para a tela.
function Space.check(free, need, label)
    label = tostring(label or "o cartão")
    if not free then
        return "Não foi possível ler o espaço livre em " .. label .. "."
    end
    if free < need then
        return "Sem espaço em " .. label .. ": precisa de " .. Space.format(need) ..
            ", livre " .. Space.format(free) .. "."
    end
    return nil
end

return Space

package.path = "KMP/game/?.lua;" .. package.path
local Space = require("space")
local MB, GB = 1024 * 1024, 1024 * 1024 * 1024

-- df -Pk: a coluna "Available" vem em KiB, na última linha.
assert(Space.parseDf("Filesystem 1024-blocks Used Available Capacity Mounted on\n" ..
    "/dev/mmcblk0p5 60000000 50000000 10000000 84% /roms\n") == 10000000 * 1024)
assert(Space.parseDf("") == nil)
assert(Space.parseDf("df: /x: No such file or directory\n") == nil)
assert(Space.parseDu("2048\t/roms/ports/.kmp/torrents/x\n") == 2048 * 1024)
assert(Space.parseDu("") == nil)

-- ZIP inteiro + 2× para a extração + 64 MB; o que já foi baixado é descontado.
assert(Space.required(100 * MB, 0) == 364 * MB)
assert(Space.required(100 * MB, 40 * MB) == 324 * MB)
assert(Space.required(100 * MB, 500 * MB) == 264 * MB, "download completo não fica negativo")

-- Arredonda para cima, com vírgula.
assert(Space.format(350 * MB) == "350 MB")
assert(Space.format(350 * MB + 1) == "351 MB")
assert(Space.format(GB) == "1,0 GB")
assert(Space.format(GB + 1) == "1,1 GB")
assert(Space.format(3 * GB + GB / 2) == "3,5 GB")

assert(Space.check(GB, GB, "SD1") == nil)
assert(Space.check(GB - 1, GB, "SD1") == "Sem espaço em SD1: precisa de 1,0 GB, livre 1024 MB.")
assert(Space.check(nil, GB, "SD2") == "Não foi possível ler o espaço livre em SD2.")

-- O caminho vai entre aspas para o shell.
local seen
local function popen(command)
    seen = command
    return {read = function() return "a 1 1 5 1% /\n" end, close = function() end}
end
assert(Space.free("/roms/it's here", popen) == 5 * 1024)
assert(seen == "df -Pk '/roms/it'\\''s here' 2>/dev/null")
print("space tests: ok")

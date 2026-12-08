#!/bin/sh
# Assina o SHA256SUMS.txt de uma release do KMP-releases com a chave Ed25519 de releases.
# Uso: tools/sign-release-sums.sh <SHA256SUMS.txt> [chave privada]
#
# Gera SHA256SUMS.txt.sig (assinatura Ed25519 crua, 64 bytes), que vai para a release junto
# com o SHA256SUMS.txt. O atualizador do Publisher só aceita uma atualização com essa
# assinatura válida. A chave privada fica fora dos repositórios e do GitHub, para que quem
# tome uma conta ou o repositório de releases não consiga publicar uma atualização aceita.
# Conferência manual, por qualquer pessoa:
#   openssl pkeyutl -verify -pubin -inkey release-signing.pub -rawin -in SHA256SUMS.txt -sigfile SHA256SUMS.txt.sig
set -eu

sums=${1:?uso: $0 <SHA256SUMS.txt> [chave privada]}
key=${2:-"$HOME/.config/kmp-release-signing/release-signing.key"}
[ -f "$sums" ] || { echo "arquivo não encontrado: $sums" >&2; exit 1; }
[ -f "$key" ] || { echo "chave privada não encontrada: $key" >&2; exit 1; }

public=$(mktemp)
trap 'rm -f "$public"' EXIT
openssl pkey -in "$key" -pubout -out "$public"
openssl pkeyutl -sign -rawin -inkey "$key" -in "$sums" -out "$sums.sig"
# Confere logo depois de assinar, com a chave pública derivada da privada.
openssl pkeyutl -verify -pubin -inkey "$public" -rawin -in "$sums" -sigfile "$sums.sig" >/dev/null
printf 'assinado: %s.sig (chave %s)\n' "$sums" \
  "$(openssl pkey -pubin -in "$public" -outform DER | sha256sum | cut -c1-16)"

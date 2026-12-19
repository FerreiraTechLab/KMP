#!/bin/sh
# Confere se os workflows do KMP-catalog são os que conhecemos, antes de aprovar uma
# publicação. O GitHub não oferece push ruleset para travar .github/workflows nesse
# repositório, e a tela de aprovação do ambiente catalog-production não mostra o que
# mudou; um workflow alterado rodaria com a chave do catálogo assim que aprovado.
#
# Uso:
#   tools/check-catalog-workflows.sh              # confere a main
#   tools/check-catalog-workflows.sh <run-id>     # confere o commit de um run esperando aprovação
#   tools/check-catalog-workflows.sh --pin        # grava os hashes atuais da main (só depois de revisar a mudança)
set -eu

repo=FerreiraTechLab/KMP-catalog
pins="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)/catalog-workflows.sha"

ref=main
mode=check
case "${1:-}" in
    --pin) mode=pin ;;
    '') ;;
    *[!0-9]*) printf 'uso: %s [run-id | --pin]\n' "$0" >&2; exit 2 ;;
    *) ref=$(gh run view "$1" -R "$repo" --json headSha -q .headSha) ;;
esac

# O sha de cada arquivo é o hash do blob no git: muda com qualquer byte do arquivo.
current=$(gh api "repos/$repo/contents/.github/workflows?ref=$ref" \
    -q '.[] | "\(.sha)  \(.path)"' | sort -k2)

if [ "$mode" = pin ]; then
    printf '%s\n' "$current" > "$pins"
    printf 'Hashes gravados em %s (ref %s):\n%s\n' "$pins" "$ref" "$current"
    exit 0
fi

if [ "$current" = "$(sort -k2 "$pins")" ]; then
    printf 'OK: os workflows de %s em %s são os conhecidos.\n' "$repo" "$ref"
    exit 0
fi

printf 'ATENÇÃO: os workflows de %s em %s mudaram. NÃO aprove a publicação.\n\n' "$repo" "$ref" >&2
printf '%s\n' "$current" | diff "$pins" - >&2 || true
printf '\nCommits que mexeram nos workflows: https://github.com/%s/commits/%s/.github/workflows\n' "$repo" "$ref" >&2
printf 'Se a mudança for nossa e estiver revisada, grave os novos hashes com --pin.\n' >&2
exit 1

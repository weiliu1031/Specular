# Select the native tlx checker binary (no JVM).
select_tlx() {
    TLX_BIN=""
    if [[ -n ${SPECULAR_NATIVE_BIN:-} ]]; then
        TLX_BIN="$SPECULAR_NATIVE_BIN/tlx"
        if [[ ! -f "$TLX_BIN" || ! -x "$TLX_BIN" ]]; then
            echo "Error: expected executable at $TLX_BIN" >&2
            return 1
        fi
    elif [[ -x "$1/_build/native/bin/tlx" ]]; then
        TLX_BIN="$1/_build/native/bin/tlx"
    else
        TLX_BIN="$(command -v tlx 2>/dev/null || true)"
    fi
    if [[ -z "$TLX_BIN" ]]; then
        echo "Error: native model checker 'tlx' not found (set SPECULAR_NATIVE_BIN or install into $1/_build/native/bin/tlx)." >&2
        return 1
    fi
}

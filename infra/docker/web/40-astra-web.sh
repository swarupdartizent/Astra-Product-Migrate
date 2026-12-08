#!/bin/sh
# Renders the deployment's settings into the web app and nginx configuration. Run by the nginx image's
# entrypoint before nginx starts; any failure stops the container (missing settings must not start a
# half-configured site).
#
#   ASTRA_OIDC_AUTHORITY        required  OIDC issuer the browser signs in with (customer Entra ID / Okta)
#   ASTRA_OIDC_CLIENT_ID        required  public (SPA) client id registered for the web app
#   ASTRA_OIDC_REDIRECT_URI     optional  default <origin>/auth/callback
#   ASTRA_OIDC_MFA_ACR_VALUES   optional  acr_values sent on step-up sign-in
#   ASTRA_API_UPSTREAM          required  API base address, scheme://host[:port] (no path)
#   ASTRA_MAX_BODY              optional  largest request body, default 64m (largest upload is 40 MB)
#   ASTRA_CSP_CONNECT_EXTRA     optional  extra origins the browser may call (space separated)
set -eu

fail() { echo "40-astra-web: $*" >&2; exit 1; }

src=/opt/astra-web/dist
out=/tmp/astra-web
rm -rf "$out"
mkdir -p "$out/html" "$out/conf"
cp -R "$src/." "$out/html/"

: "${ASTRA_OIDC_AUTHORITY:?ASTRA_OIDC_AUTHORITY is required}"
: "${ASTRA_OIDC_CLIENT_ID:?ASTRA_OIDC_CLIENT_ID is required}"
: "${ASTRA_API_UPSTREAM:?ASTRA_API_UPSTREAM is required}"
redirect="${ASTRA_OIDC_REDIRECT_URI:-}"
acr="${ASTRA_OIDC_MFA_ACR_VALUES:-}"
max_body="${ASTRA_MAX_BODY:-64m}"
connect_extra="${ASTRA_CSP_CONNECT_EXTRA:-}"

# Values are written into JavaScript string literals and nginx directives: allow only URL-safe characters
# (no quotes, backslashes, dollar signs, hashes, angle brackets, semicolons or braces).
safe() { [ -z "$2" ] || printf '%s\n' "$2" | grep -Eq '^[A-Za-z0-9._~:/?@!&()*+,=% -]*$' || fail "$1 contains characters that are not allowed"; }
safe ASTRA_OIDC_AUTHORITY "$ASTRA_OIDC_AUTHORITY"
safe ASTRA_OIDC_CLIENT_ID "$ASTRA_OIDC_CLIENT_ID"
safe ASTRA_OIDC_REDIRECT_URI "$redirect"
safe ASTRA_OIDC_MFA_ACR_VALUES "$acr"
safe ASTRA_CSP_CONNECT_EXTRA "$connect_extra"
printf '%s' "$ASTRA_OIDC_AUTHORITY" | grep -Eq '^https://[^/ ]+' \
    || [ "${ASTRA_ALLOW_INSECURE_OIDC:-}" = "1" ] || fail "ASTRA_OIDC_AUTHORITY must be an https:// URL"
printf '%s' "$ASTRA_API_UPSTREAM" | grep -Eq '^https?://[A-Za-z0-9.-]+(:[0-9]+)?$' \
    || fail "ASTRA_API_UPSTREAM must be scheme://host[:port] without a path"
printf '%s' "$max_body" | grep -Eq '^[0-9]+[kKmM]?$' || fail "ASTRA_MAX_BODY must look like 64m"

# sed replacement text: escape the characters sed treats specially (\, & and the | delimiter is not allowed).
esc() { printf '%s' "$1" | sed -e 's/[\\&]/\\&/g'; }
for f in $(grep -rl "__ASTRA_OIDC_" "$out/html" || true); do
    sed -i \
        -e "s|__ASTRA_OIDC_AUTHORITY__|$(esc "$ASTRA_OIDC_AUTHORITY")|g" \
        -e "s|__ASTRA_OIDC_CLIENT_ID__|$(esc "$ASTRA_OIDC_CLIENT_ID")|g" \
        -e "s|__ASTRA_OIDC_REDIRECT_URI__|$(esc "$redirect")|g" \
        -e "s|__ASTRA_OIDC_MFA_ACR_VALUES__|$(esc "$acr")|g" \
        "$f"
done
if grep -rq "__ASTRA_OIDC_" "$out/html"; then fail "unreplaced OIDC placeholders remain"; fi

# Content Security Policy: same-origin everything, plus the identity provider's origin for sign-in
# (discovery, token and JWKS calls, silent renew frames, form posts).
authority_origin=$(printf '%s' "$ASTRA_OIDC_AUTHORITY" | sed -E 's|^(https?://[^/]+).*|\1|')
script_hashes=$(cat "$src/.csp-script-hashes" 2>/dev/null || true)
csp="default-src 'self'; script-src 'self' $script_hashes; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' $authority_origin $connect_extra; frame-src 'self' $authority_origin; frame-ancestors 'none'; form-action 'self' $authority_origin; base-uri 'self'; object-src 'none'"
csp=$(printf '%s' "$csp" | tr -s ' ')
rm -f "$out/html/.csp-script-hashes"

# DNS resolvers for request-time resolution of the API address (the container's own resolv.conf).
resolvers=$(awk '/^nameserver/ { a = $2; if (a ~ /:/) a = "[" a "]"; printf "%s ", a }' /etc/resolv.conf)
[ -n "$resolvers" ] || fail "no nameserver in /etc/resolv.conf"

sed -e "s|@CSP@|$(esc "$csp")|" /etc/nginx/astra/security-headers.conf > "$out/conf/security-headers.inc"
sed -e "s|@RESOLVERS@|$resolvers|" \
    -e "s|@MAX_BODY@|$max_body|" \
    -e "s|@API_UPSTREAM@|$(esc "$ASTRA_API_UPSTREAM")|" \
    /etc/nginx/astra/site.conf.template > "$out/conf/site.conf"

echo "40-astra-web: configured (authority origin $authority_origin, API upstream $ASTRA_API_UPSTREAM)"

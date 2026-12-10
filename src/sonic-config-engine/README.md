# sonic-config-engine

## Deploy-time port configuration with sonic-cfggen

`sonic-cfggen` generates `CONFIG_DB.PORT` from `platform.json` and a deploy-time
`hwsku.json` supplied with `-S` / `--hwsku-config`. The selection file may live anywhere:

```json
{
    "interfaces": {
        "Ethernet0": {"default_brkout_mode": "1x100G[40G]"}
    }
}
```

Only selected platform cages or generated child ports are configured. Breakout
modes supply port attributes; `fec`, `autoneg`, and `role` may be overridden.
Modes accept whitespace between option groups, such as `4x25G (4) [10G,1G]`.
Unreadable selections and invalid breakout modes fail rather than fall back.
Unmatched interface entries are ignored.

Generate ports directly:

```shell
sonic-cfggen -k Generic \
    -p /usr/share/sonic/platform/platform.json \
    -S /tmp/deployment-hwsku.json --var-json PORT
```

This command prints configuration without applying it. Direct port generation requires `-k`.

### Selection and fallback

JSON precedence is `-S`, installed HWSKU-specific `hwsku.json`, platform-root
`hwsku.json`, then minimum generation.
Without `-p`, HWSKU-specific profiles take priority over platform-root profiles,
with usable JSON preferred to INI within each location. When neither profile
exists, minimum generation is used. Eligible CONFIG_DB data can still be
reused.
`-S` bypasses saved `PORT` but does not override INI discovery; use `-p` to force JSON.
Explicit `-p` filenames ending in `.json` are parsed as platform capabilities;
other filenames use legacy INI parsing.

**Minimum means one logical port per cage at the highest supported default speed.**
Cages without a one-port mode require an explicit selection. This fallback also
applies to other `get_port_config()` callers. Interfaces with overlapping lane
assignments are not filtered.

Direct `-k` JSON generation retains legacy `BREAKOUT_CFG` lookup from installed
HWSKU-specific `hwsku.json`, including when `-S` is supplied. Without an installed profile (i.e. Generic HWSKU),
deploy-time selections, platform-root selections and minimum generation emit
`PORT` only.

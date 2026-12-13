-- Crimson Music extras for Hyprland with the Lua config (0.56+). Tested on 0.57.
-- Add to your Lua config (for example custom/rules.lua and custom/keybinds.lua), then reload.

-- Centered floating deck. The glass look needs blur enabled in your decoration settings.
hl.window_rule({
    name    = "crimson-music",
    match   = { class = "^dev\\.kiarez\\.Crimson$" },
    float   = true,
    center  = true,
    size    = "1040 660",
    no_blur = false,
    xray    = false,
})

-- Super+M: show / hide the deck (launches it if it is not running).
hl.bind("SUPER + M", hl.dsp.exec_cmd(os.getenv("HOME") .. "/.local/bin/crimson-toggle"),
    { description = "App: Toggle Crimson Music" })

function descriptor()
    return {
        title = "Rechercher une scène",
        version = "1.0",
        author = "Clipstral",
        shortdesc = "Rechercher une scène",
        description = "Indexe la vidéo en cours et recherche une scène.",
        capabilities = {}
    }
end

local dialog
local status_label
local progress_label
local prompt
local active_uri
local token
local counter = 0
local base = "http://127.0.0.1:8765"

local function request(path, parameters)
    counter = counter + 1
    local url = base .. path .. "?n=" .. counter
    for key, value in pairs(parameters or {}) do
        url = url .. "&" .. key .. "=" .. vlc.strings.encode_uri_component(value)
    end
    local stream = vlc.stream(url)
    if not stream then return nil end
    local chunks = {}
    local length = 0
    while true do
        local chunk = stream:read(4096)
        if not chunk or chunk == "" or chunk == 0 then break end
        if type(chunk) ~= "string" then return nil end
        length = length + #chunk
        if length > 16384 then
            return {"error", "Réponse du serveur trop volumineuse."}
        end
        table.insert(chunks, chunk)
    end
    local body = table.concat(chunks)
    if body == "" then return nil end
    local result = {}
    for line in (body .. "\n"):gmatch("(.-)\n") do
        table.insert(result, vlc.strings.decode_uri(line))
    end
    return result
end

local function set_status(message)
    status_label:set_text(message)
    dialog:update()
end

local function progress(percent)
    percent = math.max(0, math.min(100, tonumber(percent) or 0))
    local filled = math.floor(percent / 5)
    progress_label:set_text("[" .. string.rep("#", filled) .. string.rep("-", 20 - filled) .. "] " .. percent .. "%")
end

local function current_uri()
    local item = vlc.input.item()
    if not item then return nil end
    return item:uri()
end

local function read_token()
    local localappdata = os.getenv("LOCALAPPDATA")
    local file = localappdata and vlc.io.open(localappdata .. "\\VLC-Clipstral\\token", "r")
    if not file then return false, "Impossible de lire la clé du serveur local." end
    token = file:read("*l")
    file:close()
    if not token or token == "" then return false, "Clé du serveur local invalide." end
    return true
end

function index_current()
    local uri = current_uri()
    if not uri then
        set_status("Ouvrez une vidéo dans VLC, puis cliquez sur Indexer.")
        return
    end
    local temp = os.getenv("TEMP")
    if not temp then
        set_status("Le dossier temporaire Windows est introuvable.")
        return
    end
    local localappdata = os.getenv("LOCALAPPDATA")
    local config = localappdata and vlc.io.open(localappdata .. "\\VLC-Clipstral\\project-path.txt", "r")
    if not config then
        set_status("Installation introuvable. Exécutez install.ps1.")
        return
    end
    local project = config:read("*l")
    config:close()
    local script = project and vlc.io.open(project .. "\\monitor.py", "r")
    if not script then
        set_status("Projet introuvable. Exécutez à nouveau install.ps1.")
        return
    end
    script:close()
    local id, directory
    for attempt = 1, 10 do
        id = string.format("%d-%06d", os.time(), math.random(0, 999999))
        directory = temp .. "\\vlc-clipstral-" .. id
        if vlc.io.mkdir(directory, "0700") == 0 then break end
        directory = nil
    end
    if not directory then
        set_status("Impossible de créer un dossier temporaire pour l'indexation.")
        return
    end
    local path = directory .. "\\request.txt"
    local file = vlc.io.open(path, "w")
    if not file then
        set_status("Impossible de préparer l'indexation.")
        return
    end
    local wrote = file:write(uri)
    file:close()
    if not wrote then
        vlc.io.unlink(path)
        set_status("Impossible d'enregistrer la demande d'indexation.")
        return
    end
    local command = 'start "" /B "%LOCALAPPDATA%\\VLC-Clipstral\\launch.cmd" ' .. id
    local exit_code = os.execute(command)
    if exit_code ~= 0 then
        vlc.io.unlink(path)
        set_status("Impossible de démarrer la fenêtre d'indexation.")
        return
    end
    active_uri = uri
    progress(0)
    set_status("Indexation en cours : consultez la fenêtre de progression.")
end

function search_scene()
    if not active_uri or current_uri() ~= active_uri then
        set_status("Indexez d'abord la vidéo en cours.")
        return
    end
    local query = prompt:get_text()
    if not query or not query:match("%S") then
        set_status("Saisissez une description de la scène.")
        return
    end
    local _, characters = query:gsub("[^\128-\191]", "")
    if characters > 2000 then
        set_status("La description dépasse 2 000 caractères.")
        return
    end
    local ok, message = read_token()
    if not ok then
        set_status(message)
        return
    end
    local status = request("/status", {token = token, uri = active_uri})
    if not status then
        set_status("Serveur indisponible. Cliquez sur Indexer la vidéo.")
        return
    end
    if status[1] == "error" then
        set_status(status[2] or "Erreur d'indexation.")
        return
    end
    progress(status[2])
    if status[1] ~= "ready" then
        set_status(status[3] or "Indexation en cours.")
        return
    end
    set_status("Recherche en cours...")
    local result = request("/search", {token = token, uri = active_uri, q = query})
    if not result then
        set_status("Le serveur ne répond pas. Cliquez sur Indexer pour le relancer.")
        return
    end
    if result[1] ~= "ok" then
        set_status(result[2] or "Erreur de recherche.")
        return
    end
    if current_uri() ~= active_uri then
        set_status("La vidéo a changé pendant la recherche.")
        return
    end
    local seconds = tonumber(result[2])
    local input = vlc.object.input()
    if not seconds or not input then
        set_status("Impossible de positionner la vidéo.")
        return
    end
    vlc.var.set(input, "time", math.floor(seconds * 1000000))
    set_status(string.format("Scène trouvée à %02d:%02d:%02d (score %s).",
        math.floor(seconds / 3600), math.floor(seconds / 60) % 60, math.floor(seconds) % 60, result[3]))
end

function activate()
    dialog = vlc.dialog("Rechercher une scène")
    status_label = dialog:add_label("Initialisation...", 1, 1, 3, 1)
    progress_label = dialog:add_label("", 1, 2, 3, 1)
    prompt = dialog:add_text_input("", 1, 3, 2, 1, 350, 25)
    dialog:add_button("Rechercher", search_scene, 3, 3, 1, 1)
    dialog:add_button("Indexer la vidéo", index_current, 1, 4, 3, 1)
    progress(0)
    dialog:show()
    dialog:update()
    index_current()
end

function close()
    vlc.deactivate()
end

function deactivate()
    if dialog then
        dialog:delete()
        dialog = nil
    end
end

-- PARASOL's rules for a job that is submitted, with sbatch, srun or salloc, in
-- the shell or in another job. slurmctld runs this for each of them, after
-- Slurm's own commands have read the options.
--
-- What only PARASOL knows goes into the job's Extra field, for the broker. What
-- would go wrong without a message is refused with one. A message to a user is
-- printed by the command, also when the job is accepted.
--
-- conf.py puts a table before this text:
--   PARASOL = {classes = {...}, models = {...}, pod_only = {...}, home = "..."}

local OPTIONS = {tres_per_node = "--gres", tres_per_job = "--gpus", tres_per_task = "--gpus-per-task", tres_per_socket = "--gpus-per-socket"}

local function has(list, value)
    for _, v in ipairs(list) do if v == value then return true end end
    return false
end

local function refuse(...)
    slurm.log_user(...)
    return slurm.ERROR
end

-- A partition here is a GPU class. Names from other clusters are common in job
-- scripts, so one that is not a class is left out, not refused
local function gpu_class(typed)
    local class, more
    for name in typed:gmatch("[^,]+") do
        if has(PARASOL.classes, name) then
            more = more or class and class ~= name
            class = class or name
        end
    end
    if not class then
        slurm.log_user("note: ignoring --partition=%s: PARASOL has no partition of that name, only GPU classes: %s", typed, table.concat(PARASOL.classes, " "))
    elseif more then
        slurm.log_user("note: --partition=%s: using %s: a job here can name only one GPU class", typed, class)
    end
    return class
end

-- "gres/gpu:A5000:2" and the like. Slurm knows the models in small letters
-- only, and does not say which ones there are. Returns the text for Slurm, and
-- the model if it is not one of ours
local function gpu_models(tres)
    local unknown
    local text = tres:gsub("(gres[/:]gpu:)([^,]+)", function(first, rest)
        rest = rest:gsub("^gpu:", "")               -- --gpus=gpu:a5000:2 is common, and Slurm does not read it
        local model = rest:match("^([^:=]+)")
        -- A number alone is a count; 1080 is a model if a count follows
        if model:match("^%d+$") and not rest:match("[:=]%d+$") then return first .. rest end
        if not has(PARASOL.models, model:lower()) then unknown = model end
        return first .. rest:lower()
    end)
    return text, unknown
end

local function inside(path, directory)
    return path == directory or path:sub(1, #directory + 1) == directory .. "/"
end

-- Is it in a directory that each pod has for itself, so that what the job writes there is gone with it? Returns that directory
local function pod_only(path)
    for _, d in ipairs(PARASOL.pod_only) do
        if inside(path, d) then return d end
    end
    return path == "/" and path
end

-- This runs in the controller's container. That has the user's directories, as all pods have, but not what is in the image of the shell or the job
local function is_here(path)
    local found = io.open(path)
    if found then found:close() end
    return found ~= nil
end

function slurm_job_submit(job, partitions, uid)
    local marks, gpus = {}, false

    if job.partition then marks.class = gpu_class(job.partition) end
    job.partition = "batch"

    -- The image of the job. For Slurm this option is a directory for runc, which PARASOL has not
    if job.container and job.container ~= "" then
        if not job.container:match("^[%w%._/:@+-]+$") then return refuse("cannot read --container=%s", job.container) end
        marks.image, job.container = job.container, ""
    end

    if job.qos == "low" or job.qos == "normal" then marks.prio, job.qos = job.qos, "" end
    -- sbatch itself drops this one without a word, as it is not a number
    if job.script and job.script:match("\n#SBATCH[^\n]*%-%-priority[= ]low%f[%W]") then marks.prio = marks.prio or "low" end

    -- --oversubscribe, if no --exclusive came after it. Slurm keeps it, but does not show it to the broker
    if job.shared == 1 then marks.share = 1 end

    if job.min_mem_per_node == 0 then
        return refuse("--mem=0 (all the memory of a node) means nothing here: a pod is made as large as the job asks. Say how much the job needs")
    end

    for field, option in pairs(OPTIONS) do
        local tres = job[field]
        if tres and tres:match("gpu") then
            local text, unknown = gpu_models(tres)
            if unknown then return refuse("%s: there is no GPU model %s here. There are: %s", option, unknown, table.concat(PARASOL.models, ", ")) end
            job[field], gpus = text, true
        end
    end
    if marks.class and not gpus then
        slurm.log_user("note: this job asks for no GPU, and will get none on a machine of class %s. For one GPU: --gpus=1", marks.class)
    end

    -- Slurm starts a job in /tmp if it does not have the directory, and the output is lost with the pod
    local directory = job.work_dir
    local alone = directory and pod_only(directory)
    local unknown = directory and not alone and not is_here(directory)
    if unknown and inside(directory, PARASOL.home) then return refuse("the pods of jobs do not have the directory %s", directory) end
    if alone or unknown then
        -- sbatch has made full paths of --output and --error
        local function lost(file) return pod_only(file) or inside(file, directory) end
        if job.script and (not job.std_out or lost(job.std_out) or job.std_err and lost(job.std_err)) then
            return refuse("%s is %s, and the job's output would be lost with the job's pod. Go to a directory in your home, or name files there with --output and --error",
                          directory, alone and "a directory of this pod alone" or "not one of your directories, which all pods have")
        end
        if unknown then slurm.log_user("note: %s is not one of your directories, which all pods have. If the job's image does not have it either, the job starts in /tmp", directory) end
    end
    -- Wherever the job starts: a file that only its pod has is lost, too, and the job is COMPLETED all the same. Slurm does not say here which files a typed srun has
    for _, o in ipairs{{"--output", job.std_out}, {"--error", job.std_err}} do
        local where = o[2] and pod_only(o[2])
        if where then return refuse("%s=%s: each pod has a %s of its own, and the file would be lost with the job's pod. Name a file in your home", o[1], o[2], where) end
    end

    -- In a batch job srun asks a step manager in the job's first pod, and needs no head. A typed srun or salloc gets none: slurmctld tells only the
    -- step manager that a pod is lost, and if that was the first one, the command would wait for ever
    if job.script then job.bitflags = job.bitflags | slurm.STEPMGR_ENABLED end

    -- --export=NAME makes Slurm ask for a login environment, which only root can get, and it would hold the job. The rest comes from the pod: job/task-prolog.sh
    if job.script and job.environment.SLURM_GET_USER_ENV == "1" then job.environment.SLURM_GET_USER_ENV = "0" end

    if job.extra then slurm.log_user("note: ignoring --extra: PARASOL uses it itself") end
    local extra = {}
    for _, name in ipairs{"image", "class", "prio", "share"} do
        if marks[name] then extra[#extra + 1] = name .. "=" .. marks[name] end
    end
    job.extra = table.concat(extra, " ")
    job.admin_comment = " "                     -- or squeue would show "(null)" where the broker's message comes later
    return slurm.SUCCESS
end

-- The broker changes jobs all the time, and a user may
function slurm_job_modify(job, record, partitions, uid)
    return slurm.SUCCESS
end

-- PARASOL's rules for a job that is submitted, with sbatch, srun or salloc, in
-- the shell or in another job. slurmctld runs this for each of them, after
-- Slurm's own commands have read the options.
--
-- What only PARASOL knows goes into the job's Extra field, for the broker. What
-- would go wrong without a message is refused with one. A message to a user is
-- printed by the command, also when the job is accepted.
--
-- conf.py puts a table before this text:
--   PARASOL = {classes = {...}, models = {...}, pod_only = {...}, home = "...",
--              galends = {classes that need a reservation}, model_class = {model = class}, default_class = "...",
--              default_minutes = N, lease_minutes = N, step_look = N}

local OPTIONS = {tres_per_node = "--gres", tres_per_job = "--gpus", tres_per_task = "--gpus-per-task", tres_per_socket = "--gpus-per-socket"}

local function has(list, value)
    for _, v in ipairs(list) do if v == value then return true end end
    return false
end

local function refuse(...)
    slurm.log_user(...)
    return slurm.ESLURM_NOT_SUPPORTED           -- the last line is then "Requested operation not supported on this system". slurm.ERROR is an "Unspecified error"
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
-- only, and does not say which ones there are. Returns the text for Slurm, the
-- model if it is not one of ours, and the model if it is
local function gpu_models(tres)
    local unknown, known
    local text = tres:gsub("(gres[/:]gpu:)([^,]+)", function(first, rest)
        rest = rest:gsub("^gpu:", "")               -- --gpus=gpu:a5000:2 is common, and Slurm does not read it
        local model = rest:match("^([^:=]+)")
        -- A number alone is a count; 1080 is a model if a count follows
        if model:match("^%d+$") and not rest:match("[:=]%d+$") then return first .. rest end
        if not has(PARASOL.models, model:lower()) then unknown = model else known = known or model:lower() end
        return first .. rest:lower()
    end)
    return text, unknown, known
end

-- --gpus=0 and --gres=gpu:0 ask for none
local function any_gpu(tres)
    for rest in tres:gmatch("gres[/:]gpu([^,]*)") do
        if not rest:match("[:=]0+$") then return true end
    end
    return false
end

-- PARASOL's meaning of --reservation: a booking in its GPU reservation system,
-- not a reservation of Slurm. slurmctld looks for one of its own only after this,
-- so the option is taken out here. Returns the mark for the broker, or nothing
-- if the text cannot be read
local function reservation(text)
    local word = text:lower()
    if word == "wait" or word == "on-demand" then return word end
    local id = word:match("^res%-(%d+)$") or word:match("^(%d+)$")
    return id and id:match("^0*([1-9]%d*)$")
end

local RESERVATION = "--reservation=%s: say res-42 for the GPU booking of that number, on-demand to run without one, or wait for whichever of your bookings fits"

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
    local marks, gpus, model = {}, false, nil

    if job.partition then marks.class = gpu_class(job.partition) end
    job.partition = "batch"

    -- Names of machines' features come from other clusters, too. The only feature here is the broker's own, the name of the gang
    for _, o in ipairs{{"--constraint", "features"}, {"--prefer", "prefer"}, {"--batch", "batch_features"}} do
        local typed = job[o[2]]
        if typed and typed ~= "" then
            slurm.log_user("note: ignoring %s=%s: PARASOL's machines have no features. To choose a GPU: -p CLASS or --gpus=MODEL:N", o[1], typed)
            job[o[2]] = ""
        end
    end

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
    -- Elsewhere --exclusive gives a job all CPUs of a machine. Without -c, pn_min_cpus is not set. No number in the note: Slurm counts --ntasks-per-gpu only after this
    if job.shared == 0 and job.pn_min_cpus == slurm.NO_VAL16 and (job.min_cpus == 1 or job.min_cpus == job.min_nodes) then
        slurm.log_user("note: --exclusive does not give you a whole machine: a pod has only this job in any case, and is as large as -c, -n and --mem say")
    end

    -- --signal, or SBATCH_SIGNAL and the like. The broker sends it when a pod is about to end, and Slurm does not show it. Without our patch 0006 these fields are nil.
    -- Slurm gives numbers with a point (10.0)
    if (job.warn_signal or 0) > 0 then marks.signal = ((job.warn_flags or 0) % 2 == 1 and "B:" or "") .. string.format("%d", job.warn_signal) end

    if job.min_mem_per_node == 0 then
        return refuse("--mem=0 (all the memory of a node) means nothing here: a pod is made as large as the job asks. Say how much the job needs")
    end

    for field, option in pairs(OPTIONS) do
        local tres = job[field]
        if tres and tres:match("gpu") then
            local text, unknown, known = gpu_models(tres)
            if unknown then return refuse("%s: there is no GPU model %s here. There are: %s", option, unknown, table.concat(PARASOL.models, ", ")) end
            job[field], gpus, model = text, gpus or any_gpu(text), model or known
        end
    end
    if marks.class and not gpus then
        -- The machines of such a class take only pods that the reservation system has let in, and it looks only at those with GPUs. The job would wait for ever
        if has(PARASOL.galends, marks.class) then
            return refuse("--partition=%s: this job asks for no GPU, and the machines of class %s are only for jobs with GPUs. For one GPU add --gpus=1. For a job without GPUs leave out --partition",
                          marks.class, marks.class)
        end
        slurm.log_user("note: this job asks for no GPU, and will get none on a machine of class %s. For one GPU: --gpus=1", marks.class)
    end

    -- Where no class needs a reservation, the option stays Slurm's own
    if #PARASOL.galends > 0 then
        local typed, asked = job.reservation, nil
        if typed and typed ~= "" then
            asked = reservation(typed)
            if not asked then return refuse(RESERVATION, typed) end
            job.reservation = ""
        end
        local class = marks.class
        if not class then if model then class = PARASOL.model_class[model] else class = PARASOL.default_class end end
        if gpus and class and has(PARASOL.galends, class) then
            marks.resv = asked
            -- Slurm fills in the time limit after this, and then nobody can see that it is only the default
            if job.time_limit == slurm.NO_VAL and job.time_min == slurm.NO_VAL then marks.untimed = 1 end
            if not asked or asked == "on-demand" then
                if marks.untimed then
                    slurm.log_user("note: this job runs on demand. After about its first %d minutes it may be stopped to make room. It ends after %g hours. For other times: --time, --time-min",
                                   PARASOL.lease_minutes, PARASOL.default_minutes / 60)
                elseif not asked then
                    slurm.log_user("note: this job runs on demand")
                end
                if not asked then slurm.log_user("note: to use a GPU booking of yours instead: --reservation=res-42 with its number, or --reservation=wait for whichever fits") end
            end
        elseif asked and asked:match("^%d") and gpus then
            return refuse("--reservation=%s: %s. Name the class of your booking with -p: %s", typed,
                          class and "this job is of class " .. class .. ", which has no bookings" or "nobody here knows the class of model " .. model, table.concat(PARASOL.galends, " "))
        elseif asked then
            slurm.log_user("note: ignoring --reservation=%s: this job %s", typed, gpus and "needs no booking" or "asks for no GPU")
        end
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

    -- Slurm refuses a job that wants its memory looked at less often than slurm.conf says, and scripts from other clusters have --acctg-freq=30. Its steps get the
    -- number from the job. Not for a typed srun: it sends its own number to the pod once more, and would be refused only there
    local look = job.script and job.acctg_freq and tonumber(job.acctg_freq:match("^%d+") or job.acctg_freq:lower():match("task=(%d+)"))
    if look and look > PARASOL.step_look then
        slurm.log_user("note: --acctg-freq=%s: using %d. The memory of steps is looked at every %d seconds or more often", job.acctg_freq, PARASOL.step_look, PARASOL.step_look)
        job.acctg_freq = tostring(PARASOL.step_look)
    end

    -- --export=NAME makes Slurm ask for a login environment, which only root can get, and it would hold the job. The rest comes from the pod: job/task-prolog.sh
    if job.script and job.environment.SLURM_GET_USER_ENV == "1" then job.environment.SLURM_GET_USER_ENV = "0" end

    if job.extra then slurm.log_user("note: ignoring --extra: PARASOL uses it itself") end
    local extra = {}
    for _, name in ipairs{"image", "class", "prio", "share", "resv", "untimed", "signal"} do
        if marks[name] then extra[#extra + 1] = name .. "=" .. marks[name] end
    end
    job.extra = table.concat(extra, " ")
    job.admin_comment = " "                     -- or squeue would show "(null)" where the broker's message comes later
    return slurm.SUCCESS
end

-- The broker changes jobs all the time, and a user may. "scontrol update
-- jobid=N reservation=res-42" is for the broker, too: it sees that the mark has
-- changed, and asks anew. So does a new time limit
function slurm_job_modify(job, record, partitions, uid)
    -- Slurm would do it. But Kubernetes lets nobody move the end of a pod to a later time, so the pods of a job that runs would end as before
    if (record.job_state or 0) % 256 > 0 and (job.time_limit and job.time_limit ~= slurm.NO_VAL and job.time_limit > record.time_limit
                                              or (job.end_time or 0) > record.end_time) then
        return refuse("a job that runs cannot get more time: Kubernetes ends its pods when the time is up that it was given at its start. " ..
                      "Save what you need, and start the next job with a longer --time")
    end
    if #PARASOL.galends > 0 and job.reservation then
        local asked = job.reservation == "" and "on-demand" or reservation(job.reservation)
        if not asked then return refuse(RESERVATION, job.reservation) end
        if record.partition ~= "batch" then return refuse("this job has its pods already, and they stay under the reservation that they have") end
        local extra = (" " .. (record.extra or "")):gsub(" resv=%S+", ""):sub(2)
        -- Before the rest: the last mark has the features that the user gave with "scontrol update", and may have spaces
        job.extra = "resv=" .. asked .. (extra ~= "" and " " .. extra or "")
        job.reservation = ""
    end
    local timed = job.time_limit and job.time_limit ~= slurm.NO_VAL or job.time_min and job.time_min ~= slurm.NO_VAL
    local extra, found = (" " .. (job.extra or record.extra or "")):gsub(" untimed=1%f[%s\0]", "", 1)
    if timed and found > 0 then job.extra = extra:sub(2) end
    return slurm.SUCCESS
end

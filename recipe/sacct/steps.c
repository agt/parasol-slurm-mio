/*
 * accounting_storage/steps: writes down the steps of jobs, for sacct. Slurm tells the plugin for the accounting of each step when it begins and when it
 * ends. In a batch job that is done by its step manager, a slurmstepd in the job's first pod, and for all other jobs by slurmctld. Here each of
 * these is a line at the end of a file on the machine's own disk, so nobody waits for the network. AccountingStorageParameters=steps=FILE names it.
 * job/node-entry.sh and head/slurm_mio/records.py bring it to the record of the jobs, and only the latter knows what the names in a line mean.
 *
 * All other functions come from Slurm's own ctld_relay, which does nothing in them. What goes wrong here never fails a step.
 * Like Slurm, this file is under the GNU General Public License, version 2 or later.
 */
#define plugin_name relay_name
#define plugin_type relay_type
#define init relay_init
#define fini relay_fini
#define acct_storage_p_get_connection relay_get_connection
#define jobacct_storage_p_step_start relay_step_start
#define jobacct_storage_p_step_complete relay_step_complete
#include "src/plugins/accounting_storage/ctld_relay/accounting_storage_ctld_relay.c"
#undef plugin_name
#undef plugin_type
#undef init
#undef fini
#undef acct_storage_p_get_connection
#undef jobacct_storage_p_step_start
#undef jobacct_storage_p_step_complete

#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>

#include "src/interfaces/jobacct_gather.h"
#include "src/interfaces/gres.h"

const char plugin_name[] = "Writer of the steps of jobs, for sacct";
const char plugin_type[] = "accounting_storage/steps";

#define BETWEEN "\x1f"		/* between two values. No text has it, or a new line, see _text() */

static char *path = NULL;

extern int init(void)
{
	char *begin = xstrstr(slurm_conf.accounting_storage_params, "steps=");

	if (begin) {
		path = xstrdup(begin + strlen("steps="));
		path[strcspn(path, ",")] = '\0';
	} else
		error("AccountingStorageParameters has no steps=FILE, so sacct will not show the steps of jobs");
	return SLURM_SUCCESS;
}

extern void fini(void)
{
	xfree(path);
}

/* Somebody may look at errno after it */
extern void *acct_storage_p_get_connection(int conn_num, uint16_t *persist_conn_flags, bool rollback, char *cluster_name)
{
	errno = 0;
	return NULL;
}

static void _number(char **line, const char *name, int64_t value)
{
	xstrfmtcat(*line, "%s%s=%"PRId64, *line ? BETWEEN : "", name, value);
}

static void _text(char **line, const char *name, const char *value)
{
	size_t before = strlen(*line);

	if (!value)
		return;
	xstrfmtcat(*line, BETWEEN "%s=%s", name, value);
	for (char *c = *line + before + strlen(BETWEEN); *c; c++)
		if ((unsigned char) *c < ' ')
			*c = ' ';
}

/* As in Slurm's tables: "1=20,2=4096". Only the numbers that are the same everywhere: another may mean something else in this pod than in the head */
static void _usage(char **line, const char *name, struct jobacctinfo *used, uint64_t *values, uint32_t share)
{
	char *text = NULL;

	for (int i = 0; values && i < used->tres_count; i++)
		if (used->tres_ids[i] < TRES_STATIC_CNT && values[i] != INFINITE64)
			xstrfmtcat(text, "%s%u=%"PRIu64, text ? "," : "", used->tres_ids[i], values[i] / share);
	_text(line, name, text);
	xfree(text);
}

/* One write for the whole line, so the lines of several threads do not mix */
static void _write(char **line)
{
	int fd;

	xstrcat(*line, "\n");
	if (path) {
		if ((fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600)) < 0 || write(fd, *line, strlen(*line)) != strlen(*line))
			error("a step is missing in %s: %m", path);
		if (fd >= 0)
			close(fd);
	}
	xfree(*line);
	errno = 0;
}

/* The steps "batch", "interactive" and "extern" are known to the head, or nobody asks for them. False for them, and for one without a number yet */
static bool _begin(char **line, step_record_t *step)
{
	if (step->step_id.step_id >= SLURM_MAX_NORMAL_STEP_ID || !step->job_ptr || !step->job_ptr->details)
		return false;
	_number(line, "job", step->job_ptr->job_id);
	_number(line, "submitted", step->job_ptr->details->submit_time);
	_number(line, "id_step", step->step_id.step_id);
	_number(line, "step_het_comp", step->step_id.step_het_comp);
	return true;
}

static uint32_t _tasks(step_record_t *step)
{
	if (step->step_layout && step->step_layout->task_cnt)
		return step->step_layout->task_cnt;
	return MAX(step->cpu_count, 1);
}

/* Without slurmdbd Slurm counts no GPUs in its own text, so they are added here as it would: the sum, and each model that it knows */
static void _tres(char **line, step_record_t *step)
{
	char *text = xstrdup(step->tres_fmt_alloc_str), *models = NULL;
	uint32_t gpu = gres_build_id("gpu");
	uint64_t all = 0;
	list_itr_t *each;
	gres_state_t *gres;

	if (step->gres_list_alloc) {
		each = list_iterator_create(step->gres_list_alloc);
		while ((gres = list_next(each))) {
			gres_step_state_t *has = gres->gres_data;
			if (gres->plugin_id != gpu || !has || !has->total_gres || has->total_gres >= NO_CONSUME_VAL64)
				continue;
			all += has->total_gres;
			if (has->type_name)
				xstrfmtcat(models, ",gres/gpu:%s=%"PRIu64, has->type_name, has->total_gres);
		}
		list_iterator_destroy(each);
	}
	if (all && !xstrstr(text, "gres/gpu"))
		xstrfmtcat(text, "%sgres/gpu=%"PRIu64"%s", text ? "," : "", all, models ? models : "");
	_text(line, "tres", text);
	xfree(models);
	xfree(text);
}

extern int jobacct_storage_p_step_start(void *db_conn, step_record_t *step)
{
	slurm_step_layout_t *layout = step->step_layout;
	char *line = NULL;

	if (!_begin(&line, step))
		return SLURM_SUCCESS;
	_number(&line, "time_start", step->start_time);
	_number(&line, "time_end", 0);
	_number(&line, "state", step->state & JOB_STATE_BASE);
	_number(&line, "timelimit", step->time_limit);
	_number(&line, "task_cnt", _tasks(step));
	_number(&line, "task_dist", layout ? layout->task_dist : 0);
	_number(&line, "nodes_alloc", layout ? layout->node_cnt : step->job_ptr->total_nodes);
	_text(&line, "nodelist", layout ? layout->node_list : step->job_ptr->nodes);
	_text(&line, "step_name", step->name);
	_tres(&line, step);
	_text(&line, "cwd", step->cwd);
	_text(&line, "std_err", step->std_err);
	_text(&line, "std_in", step->std_in);
	_text(&line, "std_out", step->std_out);
	_text(&line, "submit_line", step->submit_line);
	_write(&line);
	return SLURM_SUCCESS;
}

/* The state as in as_mysql_step_complete() */
static uint32_t _state(step_record_t *step)
{
	uint32_t state = step->state & JOB_STATE_BASE;

	if (state >= JOB_COMPLETE)
		return state;
	if (step->exit_code == SIG_OOM)
		return JOB_OOM;
	if (WIFSIGNALED(step->exit_code))
		return JOB_CANCELLED;
	return step->exit_code ? JOB_FAILED : JOB_COMPLETE;
}

extern int jobacct_storage_p_step_complete(void *db_conn, step_record_t *step)
{
	struct jobacctinfo *used = step->jobacct;
	uint32_t tasks = _tasks(step);
	char *line = NULL;

	if (!_begin(&line, step))
		return SLURM_SUCCESS;
	_number(&line, "time_end", time(NULL));
	_number(&line, "state", _state(step));
	_number(&line, "exit_code", (int32_t) step->exit_code);
	if (used) {
		_number(&line, "user_sec", used->user_cpu_sec);
		_number(&line, "user_usec", used->user_cpu_usec);
		_number(&line, "sys_sec", used->sys_cpu_sec);
		_number(&line, "sys_usec", used->sys_cpu_usec);
#define USAGE(name, share) _usage(&line, #name, used, used->name, share)
		_usage(&line, "tres_usage_in_ave", used, used->tres_usage_in_tot, tasks);
		_usage(&line, "tres_usage_out_ave", used, used->tres_usage_out_tot, tasks);
		USAGE(tres_usage_in_tot, 1);
		USAGE(tres_usage_in_max, 1);
		USAGE(tres_usage_in_max_nodeid, 1);
		USAGE(tres_usage_in_max_taskid, 1);
		USAGE(tres_usage_in_min, 1);
		USAGE(tres_usage_in_min_nodeid, 1);
		USAGE(tres_usage_in_min_taskid, 1);
		USAGE(tres_usage_out_tot, 1);
		USAGE(tres_usage_out_max, 1);
		USAGE(tres_usage_out_max_nodeid, 1);
		USAGE(tres_usage_out_max_taskid, 1);
		USAGE(tres_usage_out_min, 1);
		USAGE(tres_usage_out_min_nodeid, 1);
		USAGE(tres_usage_out_min_taskid, 1);
	}
	_write(&line);
	return SLURM_SUCCESS;
}

/* Slurm calls them without knowing their arguments. If a new version has others than ours, the compiler stops here (build.sh) */
static __typeof__(relay_get_connection) *same_connection __attribute__((unused)) = acct_storage_p_get_connection;
static __typeof__(relay_step_start) *same_start __attribute__((unused)) = jobacct_storage_p_step_start;
static __typeof__(relay_step_complete) *same_complete __attribute__((unused)) = jobacct_storage_p_step_complete;

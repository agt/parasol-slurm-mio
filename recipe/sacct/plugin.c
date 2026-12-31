/*
 * accounting_storage/sqlite: for sacct, and for nothing else. It reads the file of jobs that the head of the user's Slurm writes
 * (head/slurm_mio/records.py). bin/sacct names it in a slurm.conf of its own, so slurmctld, slurmd and srun never load it.
 *
 * A plugin has about eighty functions, and sacct needs four of them. The others come from Slurm's own ctld_relay, which does nothing in them.
 * Like Slurm, this file is under the GNU General Public License, version 2 or later.
 */
#define plugin_name relay_name
#define plugin_type relay_type
#define init relay_init
#define fini relay_fini
#define acct_storage_p_get_connection relay_get_connection
#define acct_storage_p_get_tres relay_get_tres
#define acct_storage_p_get_qos relay_get_qos
#define jobacct_storage_p_get_jobs_cond relay_get_jobs_cond
#include "src/plugins/accounting_storage/ctld_relay/accounting_storage_ctld_relay.c"
#undef plugin_name
#undef plugin_type
#undef init
#undef fini
#undef acct_storage_p_get_connection
#undef acct_storage_p_get_tres
#undef acct_storage_p_get_qos
#undef jobacct_storage_p_get_jobs_cond

const char plugin_name[] = "Reader of the jobs in an SQLite file, for sacct";
const char plugin_type[] = "accounting_storage/sqlite";

/* jobs.c */
extern list_t *jobs_get(slurmdb_job_cond_t *job_cond);
extern list_t *jobs_tres(void);

extern int init(void)
{
	return SLURM_SUCCESS;
}

extern void fini(void)
{
}

/*
 * sacct looks at errno after it, and not at the answer. Something may have left one there: an image without time zones does.
 * But the part that writes --json asks for the names of the resources and of the QOS only if the answer is not NULL. Nobody looks into it.
 */
extern void *acct_storage_p_get_connection(int conn_num, uint16_t *persist_conn_flags, bool rollback, char *cluster_name)
{
	static char connection;

	errno = 0;
	return &connection;
}

extern list_t *acct_storage_p_get_tres(void *db_conn, slurmdb_tres_cond_t *tres_cond)
{
	return jobs_tres();
}

/* What --qos means on PARASOL. The numbers are those in records.py */
extern list_t *acct_storage_p_get_qos(void *db_conn, slurmdb_qos_cond_t *qos_cond)
{
	static const char *names[] = { "normal", "low" };
	list_t *all = list_create(slurmdb_destroy_qos_rec);

	for (int i = 0; i < ARRAY_SIZE(names); i++) {
		slurmdb_qos_rec_t *qos = xmalloc(sizeof(*qos));
		slurmdb_init_qos_rec(qos, false, NO_VAL);
		qos->id = i + 1;
		qos->name = xstrdup(names[i]);
		list_append(all, qos);
	}
	return all;
}

extern list_t *jobacct_storage_p_get_jobs_cond(void *db_conn, slurmdb_job_cond_t *job_cond)
{
	return jobs_get(job_cond);
}

/* sacct calls them without knowing their arguments. If a new version has others than ours, the compiler stops here (build.sh) */
static __typeof__(relay_get_connection) *same_connection __attribute__((unused)) = acct_storage_p_get_connection;
static __typeof__(relay_get_tres) *same_tres __attribute__((unused)) = acct_storage_p_get_tres;
static __typeof__(relay_get_qos) *same_qos __attribute__((unused)) = acct_storage_p_get_qos;
static __typeof__(relay_get_jobs_cond) *same_jobs __attribute__((unused)) = jobacct_storage_p_get_jobs_cond;

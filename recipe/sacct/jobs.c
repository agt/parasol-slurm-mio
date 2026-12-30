/*
 * What Slurm's own file for reading jobs (accounting_storage/mysql/as_mysql_jobacct_process.c) needs to work on SQLite instead of MySQL:
 * the three functions with which it asks the database, and the few things that it takes from the rest of its plugin and from slurmdbd.
 * That file is compiled unchanged. So all options of sacct mean what they mean in Slurm.
 *
 * A query that SQLite does not understand is an error. But one that it understands in another way gives wrong jobs without a word: test.sh has
 * a case for each option.
 *
 * Like Slurm, this file is under the GNU General Public License, version 2 or later.
 */
#include "config.h"

#include <errno.h>
#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

#include "sqlite3.h"

#include "src/plugins/accounting_storage/mysql/accounting_storage_mysql.h"
#include "src/plugins/accounting_storage/mysql/as_mysql_jobacct_process.h"
#include "src/plugins/accounting_storage/mysql/as_mysql_util.h"

/* ---------------------------------------------------------------- what it takes from the rest of its plugin */
char *assoc_table = "assoc_table";
char *event_table = "event_table";
char *job_table = "job_table";
char *job_env_table = "job_env_table";
char *job_script_table = "job_script_table";
char *kv_table = "kv_table";
char *resv_table = "resv_table";
char *step_table = "step_table";
char *suspend_table = "suspend_table";

list_t *as_mysql_cluster_list = NULL;
pthread_rwlock_t as_mysql_cluster_list_lock = PTHREAD_RWLOCK_INITIALIZER;
static slurmdbd_conf_t no_dbd;
slurmdbd_conf_t *slurmdbd_conf = &no_dbd;

/* There is one user, and the file belongs to them: whoever can read it may see all of it */
extern bool is_user_min_admin_level(void *db_conn, slurm_auth_level_t min_level)
{
	return true;
}

extern bool is_user_any_coord(void *db_conn, slurmdb_user_rec_t *user)
{
	return false;
}

extern void user_rec_from_conn(void *db_conn, slurmdb_user_rec_t *user)
{
	memset(user, 0, sizeof(*user));
	user->uid = getuid();
}

static int _is_other_cluster(void *name, void *arg)
{
	return xstrcmp(name, slurm_conf.cluster_name);
}

extern int as_mysql_validate_cluster_list(list_t *cluster_list)
{
	char *name = cluster_list ? list_find_first(cluster_list, _is_other_cluster, NULL) : NULL;

	if (!name)
		return SLURM_SUCCESS;
	fatal("there is no cluster %s here, only %s", name, slurm_conf.cluster_name);
}

/* ---------------------------------------------------------------- the file */
/*
 * It is read as a whole into memory, for two reasons. The head replaces it every few seconds, and over NFS an old one is gone then, also for those
 * who still read it (ESTALE): so if that happens, it is read again. And no lock is needed: SQLite's do not work on every NFS.
 */
static unsigned char *_read_whole(const char *path, sqlite3_int64 *size)
{
	unsigned char *data = NULL;
	struct stat st;
	ssize_t n = 0;
	int fd = open(path, O_RDONLY | O_CLOEXEC);

	if (fd < 0)
		return NULL;
	if (fstat(fd, &st) || !st.st_size || !(data = sqlite3_malloc64(st.st_size)))
		goto bad;
	for (*size = 0; *size < st.st_size; *size += n) {
		n = read(fd, data + *size, st.st_size - *size);
		if (n < 0 && errno == EINTR)
			n = 0;
		else if (n <= 0)
			goto bad;
	}
	close(fd);
	return data;
bad:
	sqlite3_free(data);
	close(fd);
	return NULL;
}

/*
 * MySQL's SUBSTRING_INDEX(text, '1=', -1) gives what comes after the last '1='. Slurm wants the CPUs of "1=4,2=1536,1001=2" with it, and for a job with
 * GPUs it gets 2, the number of those. So here it is the first one, at the beginning of an entry. --ncpus is the only one that uses it.
 */
static void _substring_index(sqlite3_context *context, int count, sqlite3_value **value)
{
	const char *text = (const char *) sqlite3_value_text(value[0]);
	const char *key = (const char *) sqlite3_value_text(value[1]);

	while (text && key && strncmp(text, key, strlen(key)))
		if ((text = strchr(text, ',')))
			text++;
	sqlite3_result_text(context, text ? text + strlen(key) : NULL, -1, SQLITE_TRANSIENT);
}

static sqlite3 *_open(void)
{
	static sqlite3 *db = NULL;
	const char *path = xstrstr(slurm_conf.accounting_storage_params, "jobs=");
	unsigned char *data = NULL;
	sqlite3_int64 size = 0;

	if (db)
		return db;
	if (!path)
		fatal("AccountingStorageParameters does not say where the file of jobs is");
	path += strlen("jobs=");
	for (int i = 0; i < 5 && !(data = _read_whole(path, &size)); i++)
		usleep(i * 200000);
	if (!data)
		fatal("cannot read the list of your jobs, %s: %m. The head of your Slurm writes it", path);
	if (sqlite3_open(":memory:", &db) ||
	    sqlite3_deserialize(db, "main", data, size, size, SQLITE_DESERIALIZE_FREEONCLOSE | SQLITE_DESERIALIZE_READONLY) ||
	    sqlite3_create_function(db, "SUBSTRING_INDEX", 3, SQLITE_UTF8, NULL, _substring_index, NULL, NULL))
		fatal("cannot open the list of your jobs: %s", sqlite3_errmsg(db));
	return db;
}

/* ---------------------------------------------------------------- the queries */
/* What MySQL and SQLite write in different ways. An incomplete query is worse than none, so what is not here is left to SQLite, which stops at it */
static const char *dialect[][2] = {
	{ ") in ((", ") in (values (" },				/* (a, b) in ((1, 2), (3, 4)) */
	{ "CONVERT(", "cast(" },					/* only a cast makes a number of it, which is equal to '1' */
	{ ",UNSIGNED INTEGER)", " as integer)" },
};

static char *_translate(const char *query)
{
	char *out = NULL;
	bool in_text = false;

	while (*query) {
		int i = 0, count = ARRAY_SIZE(dialect);

		if (in_text && query[0] == '\\' && query[1]) {		/* MySQL's \' and \\ in a text */
			if (query[1] == '\'')
				xstrcatchar(out, '\'');
			xstrcatchar(out, query[1]);
			query += 2;
			continue;
		}
		if (*query == '\'')
			in_text = !in_text;
		while (!in_text && i < count && xstrncmp(query, dialect[i][0], strlen(dialect[i][0])))
			i++;
		if (!in_text && i < count) {
			xstrcat(out, dialect[i][1]);
			query += strlen(dialect[i][0]);
		} else
			xstrcatchar(out, *query++);
	}
	return out;
}

struct answer {
	sqlite3_stmt *statement;
	bool has_row;			/* the first one was fetched with the query, to see whether that works */
	int count;
	char **row;
};

/* sacct shows what it has after an error, and a list with some jobs missing looks like a whole one. So this ends it */
static void _failed(sqlite3 *db, const char *query)
{
	fatal("SQLite: %s, in the query: %s", sqlite3_errmsg(db), query);
}

extern MYSQL_RES *mysql_db_query_ret(mysql_conn_t *mysql_conn, char *query, bool last)
{
	MYSQL_RES *answer = xmalloc(sizeof(*answer));
	char *ours = _translate(query);
	int rc = sqlite3_prepare_v2(mysql_conn->db_conn, ours, -1, &answer->statement, NULL);

	if (rc == SQLITE_OK)
		rc = sqlite3_step(answer->statement);
	if (rc != SQLITE_ROW && rc != SQLITE_DONE)
		_failed(mysql_conn->db_conn, ours);
	xfree(ours);
	answer->has_row = (rc == SQLITE_ROW);
	answer->count = sqlite3_column_count(answer->statement);
	answer->row = xcalloc(answer->count + 1, sizeof(char *));
	return answer;
}

extern MYSQL_ROW mysql_fetch_row(MYSQL_RES *answer)
{
	if (!answer->has_row)
		return NULL;
	if (answer->row[answer->count]) {				/* not the first call */
		int rc = sqlite3_step(answer->statement);

		if (rc != SQLITE_ROW && rc != SQLITE_DONE)
			_failed(sqlite3_db_handle(answer->statement), sqlite3_sql(answer->statement));
		if (!(answer->has_row = (rc == SQLITE_ROW)))
			return NULL;
	}
	for (int i = 0; i < answer->count; i++)
		answer->row[i] = (char *) sqlite3_column_text(answer->statement, i);
	answer->row[answer->count] = "";
	return answer->row;
}

extern void mysql_free_result(MYSQL_RES *answer)
{
	if (!answer)
		return;
	sqlite3_finalize(answer->statement);
	xfree(answer->row);
	xfree(answer);
}

/* ---------------------------------------------------------------- for plugin.c */
extern list_t *jobs_tres(void)
{
	mysql_conn_t conn = { .db_conn = _open() };
	list_t *all = list_create(slurmdb_destroy_tres_rec);
	MYSQL_RES *answer = mysql_db_query_ret(&conn, "select id, type, name from tres_table order by id", false);
	MYSQL_ROW row;

	while ((row = mysql_fetch_row(answer))) {
		slurmdb_tres_rec_t *tres = xmalloc(sizeof(*tres));

		tres->id = slurm_atoul(row[0]);
		tres->type = xstrdup(row[1]);
		if (row[2] && row[2][0])
			tres->name = xstrdup(row[2]);
		list_append(all, tres);
	}
	mysql_free_result(answer);
	return all;
}

extern list_t *jobs_get(slurmdb_job_cond_t *job_cond)
{
	mysql_conn_t conn = { .db_conn = _open() };
	list_t *jobs;

	/* What the head does not write down. An empty answer would look like the truth */
	if (job_cond->used_nodes && job_cond->used_nodes[0])
		fatal("--nodelist does not work here: each job has nodes of its own");
	if (job_cond->flags & JOBCOND_FLAG_ENV)
		fatal("--env-vars does not work here: the environment of a job is not kept");
	if (job_cond->flags & JOBCOND_FLAG_SCRIPT)
		fatal("--batch-script does not work here: the script of a job is not kept. While Slurm still knows the job there is: scontrol write batch_script JOBID -");

	as_mysql_cluster_list = list_create(NULL);
	list_append(as_mysql_cluster_list, slurm_conf.cluster_name);
	jobs = as_mysql_jobacct_process_get_jobs(&conn, job_cond);
	FREE_NULL_LIST(as_mysql_cluster_list);
	return jobs;
}

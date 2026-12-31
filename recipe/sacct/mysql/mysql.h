/* In the place of MySQL's header, for the one file of Slurm's MySQL plugin that we compile (../build.sh). Its types are ours: jobs.c */
#ifndef SLURM_MIO_MYSQL_H
#define SLURM_MIO_MYSQL_H
typedef struct sqlite3 MYSQL;
typedef struct answer MYSQL_RES;
typedef char **MYSQL_ROW;
extern MYSQL_ROW mysql_fetch_row(MYSQL_RES *answer);
extern void mysql_free_result(MYSQL_RES *answer);
#endif

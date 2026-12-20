/*
 * base64.h for libjwt 1.17.2, MPL-2.0 like libjwt.
 *
 * libjwt's own base64.c comes from Apple under the Apple Public Source License 2.0, which does not go together with the GPL of
 * Slurm. Debian and Ubuntu take it out of their source archive and use libb64. Here OpenSSL, which is linked in anyway, does it.
 */
#ifndef _JWT_BASE64_H_
#define _JWT_BASE64_H_
#include <string.h>
#include <openssl/evp.h>

static inline int jwt_Base64encode(char *dst, const char *src, int len)
{
	return EVP_EncodeBlock((unsigned char *) dst, (const unsigned char *) src, len) + 1;
}

/* SRC is padded to a multiple of 4. Returns the length, 0 if SRC is no base64. */
static inline int jwt_Base64decode(char *dst, const char *src)
{
	int n = (int) strlen(src), len;

	if (n < 4 || n % 4)
		return 0;
	if ((len = EVP_DecodeBlock((unsigned char *) dst, (const unsigned char *) src, n)) < 0)
		return 0;
	/* EVP_DecodeBlock counts the padding */
	return len - (src[n - 1] == '=') - (src[n - 2] == '=');
}
#endif

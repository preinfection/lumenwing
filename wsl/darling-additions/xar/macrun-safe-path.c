
/* macrun: xar_get_safe_path
 * Summary: like xar_get_path, but the result is always a relative path that
 * stays inside the extraction directory: empty, "." and ".." components and
 * leading slashes are dropped. Returns NULL if nothing usable remains.
 * Caller needs to free the return value.
 */
char *xar_get_safe_path(xar_file_t f) {
	char *full = xar_get_path(f);
	if (full == NULL)
		return NULL;

	size_t len = strlen(full);
	char *out = malloc(len + 1);
	if (out == NULL) {
		free(full);
		return NULL;
	}
	size_t o = 0;
	char *save = NULL;
	for (char *part = strtok_r(full, "/", &save); part; part = strtok_r(NULL, "/", &save)) {
		if (part[0] == '\0' || strcmp(part, ".") == 0 || strcmp(part, "..") == 0)
			continue;
		if (o) out[o++] = '/';
		size_t n = strlen(part);
		memcpy(out + o, part, n);
		o += n;
	}
	out[o] = '\0';
	free(full);
	if (o == 0) {
		free(out);
		return NULL;
	}
	return out;
}

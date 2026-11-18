
/* macrun: ccDRBGGetRngState() returns the process-wide system RNG state,
 * the same generator ccrng() hands out. */
struct ccrng_state* ccDRBGGetRngState(void) {
	return ccrng(NULL);
}

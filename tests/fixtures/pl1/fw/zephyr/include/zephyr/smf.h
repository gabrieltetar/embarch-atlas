#ifndef ZEPHYR_SMF_H_
#define ZEPHYR_SMF_H_

#include <zephyr/kernel.h>

struct smf_ctx;
typedef void (*state_execution)(void *obj);

struct smf_state {
	const state_execution entry;
	const state_execution run;
	const state_execution exit;
};

struct smf_ctx {
	const struct smf_state *current;
	const struct smf_state *previous;
	int32_t terminate_val;
	uint32_t internal;
};

#define SMF_CREATE_STATE(_entry, _run, _exit) \
	{ \
		.entry = _entry, \
		.run = _run, \
		.exit = _exit, \
	}

#define SMF_CTX(o) ((struct smf_ctx *)o)

void smf_set_initial(struct smf_ctx *ctx, const struct smf_state *init_state);
void smf_set_state(struct smf_ctx *ctx, const struct smf_state *new_state);
int32_t smf_run_state(struct smf_ctx *ctx);

#endif

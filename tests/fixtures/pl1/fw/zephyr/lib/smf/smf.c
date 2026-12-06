#include <zephyr/smf.h>

void smf_set_initial(struct smf_ctx *ctx, const struct smf_state *init_state)
{
	ctx->current = init_state;
	if (init_state->entry != NULL) {
		init_state->entry(ctx);
	}
}

void smf_set_state(struct smf_ctx *ctx, const struct smf_state *new_state)
{
	if (ctx->current->exit != NULL) {
		ctx->current->exit(ctx);
	}
	ctx->previous = ctx->current;
	ctx->current = new_state;
	if (new_state->entry != NULL) {
		new_state->entry(ctx);
	}
}

int32_t smf_run_state(struct smf_ctx *ctx)
{
	if (ctx->current->run != NULL) {
		ctx->current->run(ctx);
	}
	return ctx->terminate_val;
}

#include <zephyr/smf.h>
#include "conn_internal.h"

#define BT_CONN_EV_CONNECT 0x1U
#define BT_CONN_EV_ESTABLISHED 0x2U

enum bt_conn_sm_state {
	BT_CONN_SM_DISCONNECTED,
	BT_CONN_SM_CONNECTING,
	BT_CONN_SM_CONNECTED,
	BT_CONN_SM_MAX,
};

static struct smf_ctx conn_ctx;
static volatile uint32_t conn_events;
static const struct smf_state conn_states[BT_CONN_SM_MAX];

static void conn_disconnected_entry(void *o)
{
	conn_events = 0U;
}

static void conn_disconnected_run(void *o)
{
	if (conn_events & BT_CONN_EV_CONNECT) {
		smf_set_state(SMF_CTX(o), &conn_states[BT_CONN_SM_CONNECTING]);
	}
}

static void conn_connecting_run(void *o)
{
	if (conn_events & BT_CONN_EV_ESTABLISHED) {
		smf_set_state(SMF_CTX(o), &conn_states[BT_CONN_SM_CONNECTED]);
	}
}

static void conn_connected_exit(void *o)
{
	conn_events = 0U;
}

static const struct smf_state conn_states[BT_CONN_SM_MAX] = {
	[BT_CONN_SM_DISCONNECTED] = SMF_CREATE_STATE(conn_disconnected_entry, conn_disconnected_run, NULL),
	[BT_CONN_SM_CONNECTING] = SMF_CREATE_STATE(NULL, conn_connecting_run, NULL),
	[BT_CONN_SM_CONNECTED] = SMF_CREATE_STATE(NULL, NULL, conn_connected_exit),
};

void bt_conn_sm_init(void)
{
	smf_set_initial(&conn_ctx, &conn_states[BT_CONN_SM_DISCONNECTED]);
}

void bt_conn_sm_process(uint32_t events)
{
	conn_events |= events;
	(void)smf_run_state(&conn_ctx);
}

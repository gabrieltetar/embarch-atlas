#include <zephyr/smf.h>
#include <zephyr/logging/log.h>
#include <pl1.h>

LOG_MODULE_REGISTER(pl1_sm);

#define PL1_EV_START 0x1U
#define PL1_EV_SYNC 0x2U
#define PL1_EV_LOW_BATT 0x4U
#define PL1_SM_TICK_MS 100
#define PL1_IDLE_SYNC_MS 60000

struct pl1_sm_obj {
	struct smf_ctx ctx;
	volatile uint32_t events;
};

struct pl1_sm_state {
	struct smf_state state;
	const char *name;
};

#define PL1_SM_STATE_DEFINE(_name, _entry, _run, _exit) \
	const struct pl1_sm_state pl1_sm_state_##_name \
		__attribute__((section("._pl1_sm_state.static." #_name), used)) = { \
		.state = SMF_CREATE_STATE(_entry, _run, _exit), \
		.name = #_name, \
	}

extern const struct pl1_sm_state pl1_sm_state_BOOT;
extern const struct pl1_sm_state pl1_sm_state_IDLE;
extern const struct pl1_sm_state pl1_sm_state_LOGGING;
extern const struct pl1_sm_state pl1_sm_state_SYNC;
extern const struct pl1_sm_state pl1_sm_state_LOW_BATT;

static struct pl1_sm_obj sm;

static void idle_timeout(struct k_timer *timer)
{
	LOG_DBG("idle timeout");
	sm.events |= PL1_EV_SYNC;
}

K_TIMER_DEFINE(idle_timer, idle_timeout, NULL);

static void boot_entry(void *o)
{
	LOG_INF("state BOOT");
	ble_svc_start();
}

static void boot_run(void *o)
{
	LOG_DBG("BOOT run");
	smf_set_state(SMF_CTX(o), &pl1_sm_state_IDLE.state);
}

static void idle_entry(void *o)
{
	LOG_INF("state IDLE");
	ph_logger_stop();
}

static void idle_run(void *o)
{
	LOG_DBG("IDLE run %u", sm.events);
	k_timer_start(&idle_timer, K_MSEC(PL1_IDLE_SYNC_MS), K_NO_WAIT);
	if (sm.events & PL1_EV_LOW_BATT) {
		smf_set_state(SMF_CTX(o), &pl1_sm_state_LOW_BATT.state);
	} else if (sm.events & PL1_EV_START) {
		smf_set_state(SMF_CTX(o), &pl1_sm_state_LOGGING.state);
	}
}

static void logging_entry(void *o)
{
	LOG_INF("state LOGGING");
	ph_logger_start();
}

static void logging_run(void *o)
{
	LOG_DBG("LOGGING run %u", sm.events);
	if (sm.events & PL1_EV_LOW_BATT) {
		smf_set_state(SMF_CTX(o), &pl1_sm_state_LOW_BATT.state);
	} else if (sm.events & PL1_EV_SYNC) {
		smf_set_state(SMF_CTX(o), &pl1_sm_state_SYNC.state);
	}
}

static void logging_exit(void *o)
{
	LOG_DBG("LOGGING exit");
	ph_logger_stop();
}

static void sync_entry(void *o)
{
	LOG_INF("state SYNC");
	sm.events &= ~PL1_EV_SYNC;
}

static void sync_run(void *o)
{
	LOG_DBG("SYNC run");
	smf_set_state(SMF_CTX(o), &pl1_sm_state_IDLE.state);
}

static void low_batt_entry(void *o)
{
	LOG_WRN("state LOW_BATT");
	ph_logger_stop();
}

PL1_SM_STATE_DEFINE(BOOT, boot_entry, boot_run, NULL);
PL1_SM_STATE_DEFINE(IDLE, idle_entry, idle_run, NULL);
PL1_SM_STATE_DEFINE(LOGGING, logging_entry, logging_run, logging_exit);
PL1_SM_STATE_DEFINE(SYNC, sync_entry, sync_run, NULL);
PL1_SM_STATE_DEFINE(LOW_BATT, low_batt_entry, NULL, NULL);

static void pl1_sm_batt_listener(const struct zbus_channel *chan)
{
	struct batt_msg msg;

	LOG_DBG("battery message");
	if (zbus_chan_read(chan, &msg, K_NO_WAIT) == 0 && msg.low) {
		ph_logger_stop();
		sm.events |= PL1_EV_LOW_BATT;
	}
}

ZBUS_LISTENER_DEFINE(pl1_sm_batt_obs, pl1_sm_batt_listener);
ZBUS_CHAN_ADD_OBS(batt_chan, pl1_sm_batt_obs);

void pl1_sm_run(void)
{
	LOG_INF("state machine start");
	smf_set_initial(SMF_CTX(&sm), &pl1_sm_state_BOOT.state);
	for (;;) {
		(void)smf_run_state(SMF_CTX(&sm));
		k_sleep(K_MSEC(PL1_SM_TICK_MS));
	}
}

#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <zephyr/shell.h>
#include <drivers/adc_afe.h>
#include <pl1.h>

LOG_MODULE_REGISTER(factory);

#define SOAK_STACK_BYTES 768
#define SOAK_PRIO 12
#define SOAK_SAMPLES 32
#define SOAK_PERIOD_MS 1000
#define DRIFT_SAMPLES 8

static struct k_thread soak_thread_data;
K_THREAD_STACK_DEFINE(soak_stack, SOAK_STACK_BYTES);
K_SEM_DEFINE(drift_go, 0, 1);
static int32_t drift_spread;

static void soak_thread(void *p1, void *p2, void *p3)
{
	const struct device *afe = DEVICE_DT_GET(DT_ORD_ph_afe);
	int32_t raw = 0;

	for (int i = 0; i < SOAK_SAMPLES; i++) {
		(void)adc_afe_read(afe, &raw);
		LOG_INF("soak at %u", (uint32_t)k_uptime_ticks());
		k_sleep(K_MSEC(SOAK_PERIOD_MS));
	}
}

static void drift_check_thread(void *p1, void *p2, void *p3)
{
	const struct device *afe = DEVICE_DT_GET(DT_ORD_ph_afe);
	int32_t raw = 0;
	int32_t lo;
	int32_t hi;

	for (;;) {
		(void)k_sem_take(&drift_go, K_FOREVER);
		LOG_INF("drift check at %u", (uint32_t)k_uptime_ticks());
		lo = INT32_MAX;
		hi = INT32_MIN;
		for (int i = 0; i < DRIFT_SAMPLES; i++) {
			if (adc_afe_read(afe, &raw) == 0) {
				lo = raw < lo ? raw : lo;
				hi = raw > hi ? raw : hi;
			}
		}
		drift_spread = hi - lo;
	}
}

K_THREAD_DEFINE(drift_check, 768, drift_check_thread, NULL, NULL, NULL, 9, 0, 0);

static int cmd_factory_soak(const struct shell *sh, size_t argc, char **argv)
{
	LOG_INF("factory soak");
	(void)k_thread_create(&soak_thread_data, soak_stack, sizeof(soak_stack), soak_thread, NULL, NULL, NULL,
			      SOAK_PRIO, 0, K_NO_WAIT);
	return 0;
}

static int cmd_factory_drift(const struct shell *sh, size_t argc, char **argv)
{
	LOG_INF("factory drift");
	k_sem_give(&drift_go);
	return shell_print_value(sh, drift_spread);
}

SHELL_STATIC_SUBCMD_SET_CREATE(sub_factory,
	SHELL_CMD_ARG(soak, NULL, "Soak the pH probe", cmd_factory_soak, 1, 0),
	SHELL_CMD_ARG(drift, NULL, "Check the pH probe's drift", cmd_factory_drift, 1, 0),
	SHELL_SUBCMD_SET_END);

SHELL_CMD_REGISTER(factory, &sub_factory, "Factory tests", NULL);

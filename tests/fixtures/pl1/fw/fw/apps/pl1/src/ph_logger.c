#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/adc_afe.h>
#include <pl1.h>

LOG_MODULE_REGISTER(ph_logger);

#define PH_ALARM_MILLI 14000

K_SEM_DEFINE(ph_run, 0, 1);
K_MSGQ_DEFINE(ph_alarms, sizeof(int32_t), 4, 4);

static const struct device *afe;
static uint32_t ph_seq;

static void ph_sample_thread(void *p1, void *p2, void *p3)
{
	struct ph_reading r;
	int32_t raw = 0;

	for (;;) {
		(void)k_sem_take(&ph_run, K_FOREVER);
		k_sem_give(&ph_run);
		if (adc_afe_read(afe, &raw) == 0) {
			r.ph_milli = ph_cal_apply(raw);
			r.seq = ph_seq++;
			LOG_DBG("sample at %u", (uint32_t)k_uptime_ticks());
			(void)k_msgq_put(&ph_readings, &r, K_NO_WAIT);
			if (r.ph_milli > PH_ALARM_MILLI) {
				LOG_WRN("ph alarm %u", (uint32_t)r.ph_milli);
				(void)k_msgq_put(&ph_alarms, &r.ph_milli, K_NO_WAIT);
			}
		}
		k_sleep(K_MSEC(DT_PH_AFE_SAMPLE_PERIOD_MS));
	}
}

K_THREAD_DEFINE(ph_sample, 1024, ph_sample_thread, NULL, NULL, NULL, 5, 0, 0);

void ph_logger_start(void)
{
	LOG_INF("ph logger start");
	k_sem_give(&ph_run);
}

void ph_logger_stop(void)
{
	LOG_INF("ph logger stop");
	k_sem_reset(&ph_run);
}

static int ph_logger_init(void)
{
	afe = DEVICE_DT_GET(DT_ORD_ph_afe);
	LOG_DBG("ph logger init");
	return device_is_ready(afe) ? 0 : -19;
}

SYS_INIT(ph_logger_init, APPLICATION, 95);

#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/isense.h>
#include <pl1.h>

LOG_MODULE_REGISTER(power_mgr);

ZBUS_CHAN_DEFINE(batt_chan, struct batt_msg, NULL, NULL, {0});

static void power_mon_thread(void *p1, void *p2, void *p3)
{
	const struct device *dev = DEVICE_DT_GET(DT_ORD_isense);
	struct batt_msg msg = {0};
	int32_t ua = 0;

	for (;;) {
		if (isense_read(dev, &ua) == 0) {
			msg.charge_ua = ua;
			msg.low = ua < 0;
			LOG_DBG("charge at %u", (uint32_t)k_uptime_ticks());
			(void)zbus_chan_pub(&batt_chan, &msg, K_NO_WAIT);
		}
		k_sleep(K_MSEC(CONFIG_POWER_MGR_PERIOD_MS));
	}
}

K_THREAD_DEFINE(power_mon, 1024, power_mon_thread, NULL, NULL, NULL, 7, 0, 0);

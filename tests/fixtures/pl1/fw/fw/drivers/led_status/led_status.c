#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/led_status.h>

LOG_MODULE_REGISTER(led_status);

struct led_status_data {
	bool on;
};

static int led_status_set(const struct device *dev, bool on)
{
	struct led_status_data *data = dev->data;

	data->on = on;
	LOG_DBG("led %u", on);
	return 0;
}

static int led_status_init(const struct device *dev)
{
	struct led_status_data *data = dev->data;

	data->on = false;
	LOG_DBG("led init");
	return 0;
}

static DEVICE_API(led_status, led_status_api) = {
	.set = led_status_set,
};

static struct led_status_data led_status_data_0;

DEVICE_DT_DEFINE(15, led_status_init, &led_status_data_0, NULL, POST_KERNEL, 70, &led_status_api, "stat_led");

#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/charger.h>

LOG_MODULE_REGISTER(charger);

struct charger_data {
	uint8_t status;
	uint32_t current_ua;
};

static int charger_status_get(const struct device *dev, uint8_t *status)
{
	struct charger_data *data = dev->data;

	*status = data->status;
	LOG_DBG("status %u", data->status);
	return 0;
}

static int charger_current_set(const struct device *dev, uint32_t micro_amps)
{
	struct charger_data *data = dev->data;

	data->current_ua = micro_amps;
	LOG_INF("current %u", micro_amps);
	return 0;
}

static int charger_init(const struct device *dev)
{
	struct charger_data *data = dev->data;

	data->current_ua = 100000U;
	LOG_DBG("charger init");
	return 0;
}

static DEVICE_API(charger, charger_api) = {
	.get_status = charger_status_get,
	.set_current = charger_current_set,
};

static struct charger_data charger_data_0;

DEVICE_DT_DEFINE(14, charger_init, &charger_data_0, NULL, POST_KERNEL, 70, &charger_api, "charger");

#include <zephyr/drivers/adc.h>
#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/isense.h>

LOG_MODULE_REGISTER(isense);

struct isense_config {
	const struct device *adc;
	uint8_t channel;
	uint32_t shunt_micro_ohms;
};

static int isense_sample(const struct device *dev, int32_t *micro_amps)
{
	const struct isense_config *cfg = dev->config;
	int32_t raw = 0;
	struct adc_sequence seq = {.channels = 1U << cfg->channel, .buffer = &raw, .resolution = 12};
	int ret = adc_read(cfg->adc, &seq);

	*micro_amps = raw * 1000 / (int32_t)cfg->shunt_micro_ohms;
	LOG_DBG("sense %u", (uint32_t)*micro_amps);
	return ret;
}

static int isense_init(const struct device *dev)
{
	const struct isense_config *cfg = dev->config;

	LOG_DBG("isense init");
	return device_is_ready(cfg->adc) ? 0 : -19;
}

static DEVICE_API(isense, isense_api) = {
	.read = isense_sample,
};

static const struct isense_config isense_config_0 = {
	.adc = DEVICE_DT_GET(DT_ORD_adc1),
	.channel = DT_ISENSE_ADC_CHANNEL,
	.shunt_micro_ohms = DT_ISENSE_SHUNT_MICRO_OHMS,
};

DEVICE_DT_DEFINE(13, isense_init, NULL, &isense_config_0, POST_KERNEL, 60, &isense_api, "isense");

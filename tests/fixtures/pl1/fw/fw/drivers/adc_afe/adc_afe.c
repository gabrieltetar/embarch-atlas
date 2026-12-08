#include <zephyr/drivers/adc.h>
#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <drivers/adc_afe.h>

LOG_MODULE_REGISTER(adc_afe);

struct adc_afe_config {
	const struct device *adc;
	uint8_t channel;
	uint32_t sample_period_ms;
};

struct adc_afe_data {
	uint8_t gain;
};

static int adc_afe_read_raw(const struct device *dev, int32_t *raw)
{
	const struct adc_afe_config *cfg = dev->config;
	struct adc_sequence seq = {.channels = 1U << cfg->channel, .buffer = raw, .resolution = 12};

	LOG_DBG("read channel %u", cfg->channel);
	return adc_read(cfg->adc, &seq);
}

static int adc_afe_gain(const struct device *dev, uint8_t gain)
{
	struct adc_afe_data *data = dev->data;

	data->gain = gain;
	LOG_DBG("gain %u", gain);
	return 0;
}

static int adc_afe_init(const struct device *dev)
{
	const struct adc_afe_config *cfg = dev->config;

	LOG_DBG("afe init");
	if (!device_is_ready(cfg->adc)) {
		LOG_ERR("adc not ready");
		return -19;
	}
	return adc_channel_setup(cfg->adc, cfg->channel);
}

static DEVICE_API(adc_afe, adc_afe_api) = {
	.read = adc_afe_read_raw,
	.set_gain = adc_afe_gain,
};

static const struct adc_afe_config adc_afe_config_0 = {
	.adc = DEVICE_DT_GET(DT_ORD_adc1),
	.channel = DT_PH_AFE_ADC_CHANNEL,
	.sample_period_ms = DT_PH_AFE_SAMPLE_PERIOD_MS,
};
static struct adc_afe_data adc_afe_data_0;

DEVICE_DT_DEFINE(12, adc_afe_init, &adc_afe_data_0, &adc_afe_config_0, POST_KERNEL, 60, &adc_afe_api, "ph_afe");

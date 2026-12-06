#include <zephyr/drivers/adc.h>
#include <zephyr/devicetree_generated.h>

struct adc_stm32_config {
	uint32_t base;
	uint8_t irq;
};

struct adc_stm32_data {
	int32_t last;
	uint32_t channels;
};

static int adc_stm32_channel_setup(const struct device *dev, uint8_t channel)
{
	struct adc_stm32_data *data = dev->data;

	data->channels |= 1U << channel;
	return 0;
}

static int adc_stm32_read(const struct device *dev, const struct adc_sequence *sequence)
{
	const struct adc_stm32_config *cfg = dev->config;
	struct adc_stm32_data *data = dev->data;

	*sequence->buffer = data->last + (int32_t)cfg->base;
	return 0;
}

void adc_stm32_isr(const void *arg)
{
	const struct device *dev = arg;
	struct adc_stm32_data *data = dev->data;

	data->last++;
}

static int adc_stm32_init(const struct device *dev)
{
	struct adc_stm32_data *data = dev->data;

	data->channels = 0U;
	return 0;
}

static DEVICE_API(adc, adc_stm32_api) = {
	.channel_setup = adc_stm32_channel_setup,
	.read = adc_stm32_read,
	.ref_internal = 3300,
};

static const struct adc_stm32_config adc_stm32_cfg_0 = {.base = 0x50040000, .irq = 18};
static struct adc_stm32_data adc_stm32_data_0;

DEVICE_DT_DEFINE(7, adc_stm32_init, &adc_stm32_data_0, &adc_stm32_cfg_0, PRE_KERNEL_1, 50, &adc_stm32_api, "adc@50040000");

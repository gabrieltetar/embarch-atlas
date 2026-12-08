#include <zephyr/devicetree_generated.h>
#include <zephyr/input/input.h>
#include <zephyr/logging/log.h>

LOG_MODULE_REGISTER(button);

struct button_config {
	uint16_t code;
};

struct button_data {
	uint32_t presses;
};

void button_isr(const void *arg)
{
	const struct device *dev = arg;
	const struct button_config *cfg = dev->config;
	struct button_data *data = dev->data;

	data->presses++;
	LOG_DBG("button %u", cfg->code);
	(void)input_report_key(dev, cfg->code, 1, true, K_NO_WAIT);
}

static int button_init(const struct device *dev)
{
	struct button_data *data = dev->data;

	data->presses = 0U;
	LOG_DBG("button init");
	return 0;
}

static const struct button_config button_config_0 = {.code = INPUT_KEY_0};
static struct button_data button_data_0;

DEVICE_DT_DEFINE(17, button_init, &button_data_0, &button_config_0, POST_KERNEL, 75, NULL, "btn_log");

static const struct button_config button_config_1 = {.code = INPUT_KEY_1};
static struct button_data button_data_1;

DEVICE_DT_DEFINE(18, button_init, &button_data_1, &button_config_1, POST_KERNEL, 75, NULL, "btn_pair");

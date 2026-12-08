#include <zephyr/input/input.h>

static struct input_event input_last;
static uint32_t input_count;

int input_report(const struct device *dev, uint8_t type, uint16_t code, int32_t value, bool sync,
		 k_timeout_t timeout)
{
	input_last.dev = dev;
	input_last.type = type;
	input_last.code = code;
	input_last.value = value;
	input_last.sync = sync;
	input_count++;
	return 0;
}

#ifndef ZEPHYR_INPUT_INPUT_H_
#define ZEPHYR_INPUT_INPUT_H_

#include <zephyr/device.h>

#define INPUT_EV_KEY 0x01U
#define INPUT_KEY_0 11U
#define INPUT_KEY_1 2U

struct input_event {
	const struct device *dev;
	uint8_t sync;
	uint8_t type;
	uint16_t code;
	int32_t value;
};

int input_report(const struct device *dev, uint8_t type, uint16_t code, int32_t value, bool sync,
		 k_timeout_t timeout);

static inline int input_report_key(const struct device *dev, uint16_t code, int32_t value, bool sync,
				   k_timeout_t timeout)
{
	return input_report(dev, INPUT_EV_KEY, code, value != 0, sync, timeout);
}

#endif

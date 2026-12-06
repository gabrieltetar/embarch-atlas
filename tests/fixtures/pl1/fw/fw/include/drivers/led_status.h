#ifndef PL1_DRIVERS_LED_STATUS_H_
#define PL1_DRIVERS_LED_STATUS_H_

#include <zephyr/device.h>

struct led_status_driver_api {
	int (*set)(const struct device *dev, bool on);
};

#endif

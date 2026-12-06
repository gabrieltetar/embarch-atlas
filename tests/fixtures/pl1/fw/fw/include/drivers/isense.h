#ifndef PL1_DRIVERS_ISENSE_H_
#define PL1_DRIVERS_ISENSE_H_

#include <zephyr/device.h>

struct isense_driver_api {
	int (*read)(const struct device *dev, int32_t *micro_amps);
};

static inline int isense_read(const struct device *dev, int32_t *micro_amps)
{
	return DEVICE_API_GET(isense, dev)->read(dev, micro_amps);
}

#endif

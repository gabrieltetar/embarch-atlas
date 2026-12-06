#ifndef PL1_DRIVERS_CHARGER_H_
#define PL1_DRIVERS_CHARGER_H_

#include <zephyr/device.h>

struct charger_driver_api {
	int (*get_status)(const struct device *dev, uint8_t *status);
	int (*set_current)(const struct device *dev, uint32_t micro_amps);
};

static inline int charger_get_status(const struct device *dev, uint8_t *status)
{
	const struct charger_driver_api *api = (const struct charger_driver_api *)dev->api;

	return api->get_status(dev, status);
}

static inline int charger_set_current(const struct device *dev, uint32_t micro_amps)
{
	const struct charger_driver_api *api = (const struct charger_driver_api *)dev->api;

	return api->set_current(dev, micro_amps);
}

#endif

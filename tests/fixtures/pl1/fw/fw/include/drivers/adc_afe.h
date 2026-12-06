#ifndef PL1_DRIVERS_ADC_AFE_H_
#define PL1_DRIVERS_ADC_AFE_H_

#include <zephyr/device.h>

struct adc_afe_driver_api {
	int (*read)(const struct device *dev, int32_t *raw);
	int (*set_gain)(const struct device *dev, uint8_t gain);
};

static inline int adc_afe_read(const struct device *dev, int32_t *raw)
{
	const struct adc_afe_driver_api *api = (const struct adc_afe_driver_api *)dev->api;

	return api->read(dev, raw);
}

static inline int adc_afe_set_gain(const struct device *dev, uint8_t gain)
{
	const struct adc_afe_driver_api *api = (const struct adc_afe_driver_api *)dev->api;

	return api->set_gain(dev, gain);
}

#endif

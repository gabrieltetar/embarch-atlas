#ifndef ZEPHYR_DRIVERS_ADC_H_
#define ZEPHYR_DRIVERS_ADC_H_

#include <zephyr/device.h>

struct adc_sequence {
	uint32_t channels;
	int32_t *buffer;
	uint8_t resolution;
};

struct adc_driver_api {
	int (*channel_setup)(const struct device *dev, uint8_t channel);
	int (*read)(const struct device *dev, const struct adc_sequence *sequence);
	uint16_t ref_internal;
};

static inline int z_impl_adc_read(const struct device *dev, const struct adc_sequence *sequence)
{
	const struct adc_driver_api *api = (const struct adc_driver_api *)dev->api;

	return api->read(dev, sequence);
}

static inline int adc_read(const struct device *dev, const struct adc_sequence *sequence)
{
	return z_impl_adc_read(dev, sequence);
}

static inline int adc_channel_setup(const struct device *dev, uint8_t channel)
{
	const struct adc_driver_api *api = (const struct adc_driver_api *)dev->api;

	return api->channel_setup(dev, channel);
}

#endif

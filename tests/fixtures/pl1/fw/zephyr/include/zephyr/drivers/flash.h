#ifndef ZEPHYR_DRIVERS_FLASH_H_
#define ZEPHYR_DRIVERS_FLASH_H_

#include <zephyr/device.h>

struct flash_driver_api {
	int (*read)(const struct device *dev, long offset, void *data, size_t len);
	int (*write)(const struct device *dev, long offset, const void *data, size_t len);
	int (*erase)(const struct device *dev, long offset, size_t size);
};

static inline int z_impl_flash_read(const struct device *dev, long offset, void *data, size_t len)
{
	const struct flash_driver_api *api = (const struct flash_driver_api *)dev->api;

	return api->read(dev, offset, data, len);
}

static inline int flash_read(const struct device *dev, long offset, void *data, size_t len)
{
	return z_impl_flash_read(dev, offset, data, len);
}

static inline int z_impl_flash_write(const struct device *dev, long offset, const void *data, size_t len)
{
	const struct flash_driver_api *api = (const struct flash_driver_api *)dev->api;

	return api->write(dev, offset, data, len);
}

static inline int flash_write(const struct device *dev, long offset, const void *data, size_t len)
{
	return z_impl_flash_write(dev, offset, data, len);
}

#endif

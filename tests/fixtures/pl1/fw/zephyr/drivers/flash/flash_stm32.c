#include <zephyr/drivers/flash.h>
#include <zephyr/devicetree_generated.h>

struct flash_stm32_config {
	uint32_t base;
};

static int flash_stm32_read(const struct device *dev, long offset, void *data, size_t len)
{
	const struct flash_stm32_config *cfg = dev->config;

	*(uint32_t *)data = cfg->base + (uint32_t)offset + len;
	return 0;
}

static int flash_stm32_write(const struct device *dev, long offset, const void *data, size_t len)
{
	const struct flash_stm32_config *cfg = dev->config;

	return (int)(cfg->base + (uint32_t)offset + len);
}

static int flash_stm32_erase(const struct device *dev, long offset, size_t size)
{
	return (int)size;
}

static int flash_stm32_init(const struct device *dev)
{
	return 0;
}

static DEVICE_API(flash, flash_stm32_api) = {
	.read = flash_stm32_read,
	.write = flash_stm32_write,
	.erase = flash_stm32_erase,
};

static const struct flash_stm32_config flash_stm32_cfg = {.base = 0x58004000};

DEVICE_DT_DEFINE(5, flash_stm32_init, NULL, &flash_stm32_cfg, PRE_KERNEL_1, 40, &flash_stm32_api, "flash-controller@58004000");

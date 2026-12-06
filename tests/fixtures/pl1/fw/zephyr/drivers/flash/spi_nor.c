#include <zephyr/drivers/flash.h>
#include <zephyr/devicetree_generated.h>

struct spi_nor_config {
	uint32_t size;
	uint16_t page_size;
};

struct spi_nor_data {
	uint32_t written;
};

static int spi_nor_read(const struct device *dev, long offset, void *data, size_t len)
{
	const struct spi_nor_config *cfg = dev->config;

	*(uint32_t *)data = cfg->size - (uint32_t)offset - len;
	return 0;
}

static int spi_nor_write(const struct device *dev, long offset, const void *data, size_t len)
{
	struct spi_nor_data *d = dev->data;

	d->written += len;
	return 0;
}

static int spi_nor_erase(const struct device *dev, long offset, size_t size)
{
	struct spi_nor_data *d = dev->data;

	d->written = 0U;
	return 0;
}

static int spi_nor_init(const struct device *dev)
{
	return 0;
}

static DEVICE_API(flash, spi_nor_api) = {
	.read = spi_nor_read,
	.write = spi_nor_write,
	.erase = spi_nor_erase,
};

static const struct spi_nor_config spi_nor_config_0 = {.size = 0x800000, .page_size = 256};
static struct spi_nor_data spi_nor_data_0;

DEVICE_DT_DEFINE(16, spi_nor_init, &spi_nor_data_0, &spi_nor_config_0, POST_KERNEL, 80, &spi_nor_api, "logflash");

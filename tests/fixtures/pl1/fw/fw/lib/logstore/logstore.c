#include <zephyr/drivers/flash.h>
#include <zephyr/devicetree_generated.h>
#include <zephyr/logging/log.h>
#include <pl1.h>

LOG_MODULE_REGISTER(logstore);

K_MSGQ_DEFINE(ph_readings, sizeof(struct ph_reading), 16, 4);

static const struct device *log_dev;
static long log_offset;

static void logstore_flush(struct k_work *work)
{
	struct k_work_delayable *dwork = k_work_delayable_from_work(work);
	struct ph_reading r;

	while (k_msgq_get(&ph_readings, &r, K_NO_WAIT) == 0) {
		if (flash_write(log_dev, log_offset, &r, sizeof(r)) == 0) {
			log_offset += (long)sizeof(r);
		}
	}
	LOG_DBG("flushed to %u", (uint32_t)log_offset);
	(void)k_work_schedule(dwork, K_MSEC(1000));
}

static K_WORK_DELAYABLE_DEFINE(flush_work, logstore_flush);

static int logstore_init(void)
{
	log_dev = DEVICE_DT_GET(DT_ORD_logflash);
	LOG_DBG("logstore init");
	(void)k_work_schedule(&flush_work, K_MSEC(1000));
	return 0;
}

SYS_INIT(logstore_init, APPLICATION, 80);

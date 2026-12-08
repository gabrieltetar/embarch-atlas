#include <zephyr/device.h>
#include <zephyr/bluetooth/gatt.h>
#include <zephyr/logging/log.h>
#include <pl1.h>

LOG_MODULE_REGISTER(ble_svc);

static const struct bt_uuid log_svc_uuid = {.type = 2, .val = 0xfe10};
static const struct bt_uuid log_chr_uuid = {.type = 2, .val = 0xfe11};
static uint32_t ble_ready;

static ssize_t log_fetch(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len,
			 uint16_t offset)
{
	LOG_DBG("log fetch at %u", offset);
	return 0;
}

BT_GATT_SERVICE_DEFINE(pl1_log_svc,
	BT_GATT_PRIMARY_SERVICE(&log_svc_uuid),
	BT_GATT_CHARACTERISTIC(&log_chr_uuid, log_fetch, NULL));

static void advertise_handler(struct k_work *work)
{
	LOG_DBG("advertise");
	(void)bt_le_adv_start(NULL, NULL, 0);
}

K_WORK_DEFINE(advertise_work, advertise_handler);

void ble_svc_start(void)
{
	LOG_INF("ble start");
	(void)bt_enable(NULL);
	(void)k_work_submit(&advertise_work);
}

static int ble_svc_init(void)
{
	ble_ready = 1U;
	LOG_DBG("ble ready %u", ble_ready);
	return 0;
}

SYS_INIT(ble_svc_init, APPLICATION, 90);

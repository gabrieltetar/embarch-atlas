#ifndef ZEPHYR_BLUETOOTH_GATT_H_
#define ZEPHYR_BLUETOOTH_GATT_H_

#include <zephyr/kernel.h>

typedef int ssize_t;

struct bt_uuid {
	uint8_t type;
	uint16_t val;
};

struct bt_conn;
struct bt_gatt_attr;

typedef ssize_t (*bt_gatt_attr_read_func_t)(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf,
					    uint16_t len, uint16_t offset);
typedef ssize_t (*bt_gatt_attr_write_func_t)(struct bt_conn *conn, const struct bt_gatt_attr *attr,
					     const void *buf, uint16_t len, uint16_t offset, uint8_t flags);

struct bt_gatt_attr {
	const struct bt_uuid *uuid;
	bt_gatt_attr_read_func_t read;
	bt_gatt_attr_write_func_t write;
	void *user_data;
	uint16_t handle;
	uint16_t perm;
};

struct bt_gatt_service_static {
	const struct bt_gatt_attr *attrs;
	size_t attr_count;
};

ssize_t bt_gatt_attr_read_service(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len,
				  uint16_t offset);
ssize_t bt_gatt_attr_read_chrc(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len,
			       uint16_t offset);

#define BT_GATT_PRIMARY_SERVICE(_uuid) \
	{.uuid = (_uuid), .read = bt_gatt_attr_read_service, .write = NULL, .user_data = NULL, .perm = 1}
#define BT_GATT_CHARACTERISTIC(_uuid, _read, _write) \
	{.uuid = (_uuid), .read = bt_gatt_attr_read_chrc, .write = NULL, .user_data = NULL, .perm = 1}, \
	{.uuid = (_uuid), .read = (_read), .write = (_write), .user_data = NULL, .perm = 1}

#define BT_GATT_SERVICE_DEFINE(_name, ...) \
	static const struct bt_gatt_attr attr_##_name[] = {__VA_ARGS__}; \
	const STRUCT_SECTION_ITERABLE(bt_gatt_service_static, _name) = { \
		.attrs = attr_##_name, \
		.attr_count = ARRAY_SIZE(attr_##_name), \
	}

int bt_enable(void *cb);
int bt_le_adv_start(const void *param, const void *ad, size_t ad_len);

#endif

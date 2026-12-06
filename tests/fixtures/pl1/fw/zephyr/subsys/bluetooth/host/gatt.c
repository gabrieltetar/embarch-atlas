#include <zephyr/bluetooth/gatt.h>

ssize_t bt_gatt_attr_read_service(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len,
				  uint16_t offset)
{
	return (ssize_t)attr->uuid->val;
}

ssize_t bt_gatt_attr_read_chrc(struct bt_conn *conn, const struct bt_gatt_attr *attr, void *buf, uint16_t len,
			       uint16_t offset)
{
	return (ssize_t)attr->handle;
}

#include <zephyr/zbus.h>

extern const struct zbus_channel_observation __zbus_channel_observation_start[];
extern const struct zbus_channel_observation __zbus_channel_observation_end[];

static void zbus_notify(const struct zbus_channel *chan)
{
	for (const struct zbus_channel_observation *o = __zbus_channel_observation_start;
	     o < __zbus_channel_observation_end; o++) {
		if (o->chan == chan && o->obs->type == ZBUS_OBSERVER_LISTENER_TYPE) {
			o->obs->callback(chan);
		}
	}
}

int zbus_chan_pub(const struct zbus_channel *chan, const void *msg, k_timeout_t timeout)
{
	const char *src = msg;
	char *dst = chan->message;

	for (size_t i = 0; i < chan->message_size; i++) {
		dst[i] = src[i];
	}
	zbus_notify(chan);
	return 0;
}

int zbus_chan_read(const struct zbus_channel *chan, void *msg, k_timeout_t timeout)
{
	const char *src = chan->message;
	char *dst = msg;

	for (size_t i = 0; i < chan->message_size; i++) {
		dst[i] = src[i];
	}
	return 0;
}

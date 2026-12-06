#include <zephyr/kernel.h>

int z_impl_k_msgq_put(struct k_msgq *msgq, const void *data, k_timeout_t timeout)
{
	const char *src = data;

	if (msgq->used_msgs >= msgq->max_msgs) {
		return -1;
	}
	for (size_t i = 0; i < msgq->msg_size; i++) {
		msgq->write_ptr[i] = src[i];
	}
	msgq->used_msgs++;
	return 0;
}

int z_impl_k_msgq_get(struct k_msgq *msgq, void *data, k_timeout_t timeout)
{
	char *dst = data;

	if (msgq->used_msgs == 0U) {
		return -1;
	}
	for (size_t i = 0; i < msgq->msg_size; i++) {
		dst[i] = msgq->read_ptr[i];
	}
	msgq->used_msgs--;
	return 0;
}

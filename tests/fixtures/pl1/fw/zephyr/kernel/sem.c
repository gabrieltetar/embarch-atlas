#include <zephyr/kernel.h>

void z_impl_k_sem_give(struct k_sem *sem)
{
	if (sem->count < sem->limit) {
		sem->count++;
	}
}

int z_impl_k_sem_take(struct k_sem *sem, k_timeout_t timeout)
{
	if (sem->count == 0U) {
		return -1;
	}
	sem->count--;
	return 0;
}

void z_impl_k_sem_reset(struct k_sem *sem)
{
	sem->count = 0U;
}

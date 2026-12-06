#include <zephyr/kernel.h>
#include <zephyr/device.h>

struct k_work_q k_sys_work_q;
K_THREAD_STACK_DEFINE(sys_work_q_stack, 1024);

static void work_queue_main(void *workq_ptr, void *p2, void *p3)
{
	struct k_work_q *queue = workq_ptr;
	struct k_work *work = queue->pending.next;

	while (work != NULL) {
		work->handler(work);
		work = work->node.next;
	}
}

int k_work_submit(struct k_work *work)
{
	work->queue = &k_sys_work_q;
	k_sys_work_q.pending.next = work;
	return 1;
}

int k_work_schedule(struct k_work_delayable *dwork, k_timeout_t delay)
{
	dwork->timeout.dticks = delay.ticks;
	return k_work_submit(&dwork->work);
}

void k_work_queue_start(struct k_work_q *queue, k_thread_stack_t *stack, size_t stack_size, int prio,
			const void *cfg)
{
	(void)k_thread_create(&queue->thread, stack, stack_size, work_queue_main, queue, NULL, NULL, prio, 0,
			      K_NO_WAIT);
}

static int k_sys_work_q_init(void)
{
	k_work_queue_start(&k_sys_work_q, sys_work_q_stack, sizeof(sys_work_q_stack), -1, NULL);
	return 0;
}

SYS_INIT(k_sys_work_q_init, POST_KERNEL, 10);

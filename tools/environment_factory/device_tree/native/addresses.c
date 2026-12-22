/* Run the upstream mapper over its generated device tree. This is an isolated
 * host-side translation unit. No firmware image or target peripherals. */
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include "/zmk/app/src/matrix_transform.c"
#include <zephyr/devicetree/gpio.h>

static void emit(const char *node, zmk_matrix_transform_t transform) {
    printf("%s %u %u %u %u", node, transform->rows, transform->columns,
           transform->row_offset, transform->col_offset);
    for (int r = 0; r < transform->rows; ++r) {
        for (int c = 0; c < transform->columns; ++c) {
            int position = zmk_matrix_transform_row_column_to_position(transform,r,c);
            printf(" %d", position);
        }
    }
    puts("");
}

#define REPORT(node_id) emit(DT_NODE_PATH(node_id), ZMK_MATRIX_TRANSFORM_T_FOR_NODE(node_id));

#define LAYOUT(node) printf("layout %s\n", DT_NODE_PATH(node));
#define PIN(node, prop, i) \
    printf("pin %s %s %d %s %d %d\n", DT_NODE_PATH(node), #prop, i, \
           DT_NODE_PATH(DT_GPIO_CTLR_BY_IDX(node, prop, i)), \
           DT_GPIO_PIN_BY_IDX(node, prop, i), DT_GPIO_FLAGS_BY_IDX(node, prop, i));
#define PAIRS(node) DT_FOREACH_PROP_ELEM(node, row_gpios, PIN) \
                    DT_FOREACH_PROP_ELEM(node, col_gpios, PIN)
#define DIRECT(node) DT_FOREACH_PROP_ELEM(node, input_gpios, PIN)

int main(void) {
    DT_FOREACH_STATUS_OKAY(zmk_physical_layout, LAYOUT)
    DT_FOREACH_STATUS_OKAY(zmk_kscan_gpio_matrix, PAIRS)
    DT_FOREACH_STATUS_OKAY(zmk_kscan_gpio_direct, DIRECT)
#if DT_HAS_COMPAT_STATUS_OKAY(zmk_matrix_transform)
    DT_FOREACH_STATUS_OKAY(zmk_matrix_transform, REPORT)
#else
    emit("-", &zmk_matrix_transform_default);
#endif
    return 0;
}

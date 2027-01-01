`timescale 1ns / 1ps

// Register bus: axi_slave between a model of the processor and modules that
// answer after 1 to 6 cycles, at once (unused regions) or never.
// - each write reaches the right address once, with its data;
// - each read returns the value of its address, with its ID;
// - the address and the data are stable from the strobe to the answer;
// - an access without answer ends after 32 cycles.
module red_pitaya_bus_tb;

logic clk = 1'b0;
logic rstn = 1'b0;
always #4 clk = ~clk;

logic [11:0] awid = 0, arid = 0;
logic [31:0] awaddr = 0, araddr = 0, wdata = 0;
logic        awvalid = 0, wvalid = 0, arvalid = 0;
wire         awready, wready, bvalid, arready, rvalid, rlast;
wire  [11:0] bid, rid;
wire  [1:0]  bresp, rresp;
wire  [31:0] rdata;

wire  [31:0] sys_addr, sys_wdata;
wire         sys_wen, sys_ren;
logic [31:0] sys_rdata = 0;
logic        module_ack = 0;

localparam [2:0] UNUSED = 5, SILENT = 6;  // regions, bits 22:20 of the address
wire sys_ack = module_ack || sys_addr[22:20] == UNUSED;

axi_slave #(.AXI_DW(32), .AXI_AW(32), .AXI_IW(12)) dut (
   .axi_clk_i(clk), .axi_rstn_i(rstn),
   .axi_awid_i(awid), .axi_awaddr_i(awaddr), .axi_awlen_i(4'd0), .axi_awsize_i(3'b010),
   .axi_awburst_i(2'b01), .axi_awlock_i(2'b00), .axi_awcache_i(4'd0), .axi_awprot_i(3'd0),
   .axi_awvalid_i(awvalid), .axi_awready_o(awready),
   .axi_wid_i(awid), .axi_wdata_i(wdata), .axi_wstrb_i(4'hf), .axi_wlast_i(1'b1),
   .axi_wvalid_i(wvalid), .axi_wready_o(wready),
   .axi_bid_o(bid), .axi_bresp_o(bresp), .axi_bvalid_o(bvalid), .axi_bready_i(1'b1),
   .axi_arid_i(arid), .axi_araddr_i(araddr), .axi_arlen_i(4'd0), .axi_arsize_i(3'b010),
   .axi_arburst_i(2'b01), .axi_arlock_i(2'b00), .axi_arcache_i(4'd0), .axi_arprot_i(3'd0),
   .axi_arvalid_i(arvalid), .axi_arready_o(arready),
   .axi_rid_o(rid), .axi_rdata_o(rdata), .axi_rresp_o(rresp), .axi_rlast_o(rlast),
   .axi_rvalid_o(rvalid), .axi_rready_i(1'b1),
   .sys_addr_o(sys_addr), .sys_wdata_o(sys_wdata), .sys_sel_o(), .sys_wen_o(sys_wen),
   .sys_ren_o(sys_ren), .sys_rdata_i(sys_rdata), .sys_err_i(1'b0), .sys_ack_i(sys_ack)
);

integer errors = 0;
integer checks = 0;

task check(input logic ok, input string message);
   checks++;
   if (!ok) begin
      errors++;
      if (errors < 20) $display("%0t %s", $time, message);
   end
endtask

// modules: 64 registers, that answer after a delay that depends on the address
logic [31:0] registers [0:63];
integer writes = 0, reads = 0, countdown = 0;
logic [31:0] strobe_addr;
wire  [5:0]  index = {sys_addr[22:20], sys_addr[4:2]};

always @(posedge clk) begin
   module_ack <= 1'b0;
   if (sys_wen) begin
      writes++;
      registers[index] <= sys_wdata;
   end
   if (sys_ren) reads++;
   if (sys_wen || sys_ren) begin
      strobe_addr <= sys_addr;
      countdown = sys_addr[22:20] == SILENT || sys_addr[22:20] == UNUSED ? 0
                                                                        : 1 + sys_addr[4:2] % 6;
   end else if (countdown > 0)
      check(sys_addr === strobe_addr, "the address changed before the answer");
   if (countdown > 0) begin
      countdown--;
      if (countdown == 0) begin
         module_ack <= 1'b1;
         sys_rdata <= registers[index];
      end
   end
end

// processor
task automatic write(input logic [31:0] address, value, input integer data_delay);
   integer previous, cycles;
   previous = writes;
   @(posedge clk); #1;
   awvalid = 1; awaddr = address; awid = $urandom;
   fork
      begin
         do @(negedge clk); while (!awready);
         @(posedge clk); #1 awvalid = 0;
         awaddr = $urandom;                // it is only valid with awvalid
      end
      begin
         repeat (data_delay) @(posedge clk);
         #1 wvalid = 1; wdata = value;
         do @(negedge clk); while (!wready);
         @(posedge clk); #1 wvalid = 0;
         wdata = $urandom;
      end
   join
   cycles = 0;
   while (!bvalid && cycles < 100) begin @(negedge clk); cycles++; end
   check(bvalid && bid === awid, "write without answer, or with a wrong ID");
   check(bresp === (address[22:20] == SILENT ? 2'b10 : 2'b00), "wrong response of a write");
   repeat (2) @(posedge clk);
   check(writes == previous + 1, "a write did not reach the bus once");
endtask

task automatic read(input logic [31:0] address, expected);
   integer previous, cycles;
   previous = reads;
   @(posedge clk); #1;
   arvalid = 1; araddr = address; arid = $urandom;
   do @(negedge clk); while (!arready);
   @(posedge clk); #1 arvalid = 0;
   araddr = $urandom;
   cycles = 0;
   while (!rvalid && cycles < 100) begin @(negedge clk); cycles++; end
   check(rvalid && rlast && rid === arid, "read without answer, or with a wrong ID");
   if (address[22:20] != SILENT && address[22:20] != UNUSED)
      check(rdata === expected, "wrong value read");
   check(rresp === (address[22:20] == SILENT ? 2'b10 : 2'b00), "wrong response of a read");
   repeat (2) @(posedge clk);
   check(reads == previous + 1, "a read did not reach the bus once");
endtask

function automatic logic [31:0] address_of(input logic [5:0] register_index);
   return 32'h40000000 | register_index[5:3] << 20 | register_index[2:0] << 2;
endfunction

logic [31:0] model [0:63];
logic [5:0]  i, j;
logic [31:0] value;

initial begin
   #2ms $display("the bus is blocked");
   $finish;
end

initial begin
   foreach (registers[k]) begin
      registers[k] = $urandom;
      model[k] = registers[k];
   end
   repeat (5) @(posedge clk);
   #1 rstn = 1;
   repeat (4000) begin
      i = $urandom; j = $urandom; value = $urandom;
      case ($urandom_range(3))
         0: read(address_of(i), model[i]);
         1: begin
            model[i] = value;
            // (unused regions answer before the data arrives)
            write(address_of(i), value, i[5:3] == UNUSED ? 0 : $urandom_range(3));
         end
         2: begin                          // both at once: the write comes first
            model[i] = value;
            fork
               write(address_of(i), value, 0);
               read(address_of(j), model[j]);
            join
         end
         3: begin                          // a write that waits for the end of a read
            fork
               read(address_of(j), model[j]);
               begin
                  @(posedge clk);
                  write(address_of(i), value, 0);
               end
            join
            model[i] = value;
         end
      endcase
      repeat ($urandom_range(3)) @(posedge clk);
   end
   foreach (model[k]) read(address_of(k), model[k]);
   $display("%0d writes, %0d reads, %0d checks, %0d errors", writes, reads, checks, errors);
   if (errors == 0 && writes > 1000 && reads > 1000) $display("BUS_TEST_PASS");
   $finish;
end

endmodule



//标签栏下拉列表
		$(".navigation_tab_menu").hide();
		
	    $(".navigation_tab").each(function(){
	    $(this).mouseover(function (){  
			  $(this).find(".navigation_tab_menu").show();
             
        }).mouseout(function (){  
			  $(this).find(".navigation_tab_menu").hide();
             
        });
			
			
		})
		
		
		$(".news_list_bg").each(function(){
			$(".news_list_bg").eq(0).show();
			$(".news_list_bg").eq(1).hide();
			$(".news_list_bg").eq(2).hide();
			$(".news_list_bg").eq(3).hide();
			
		})
		
	   //鼠标移入，加样式
		$(".news_class_tlt").each(function(){
	    $(this).mouseover(function (){  
			  $(this).addClass("news_class_tlt_now")
              $(this).siblings().removeClass("news_class_tlt_now");
			  var id=$(this).attr("id");
			  $(".news_list_bg").hide(); 
			  $("#news_list_"+id).show();
			  	
        }).mouseout(function (){  
			 // $(this).find(".navigation_tab_menu").hide();
             
        });
			
		})
		
				//
		
		$(".index_chart").hide();
		$(".index_chart").eq(0).show();
		$(".index_class").find("li").each(function(){
	    $(this).mouseover(function (){  
			  $(this).addClass("index_class_tlt_now")
              $(this).siblings().removeClass("index_class_tlt_now");
			  var id=$(this).attr("id");
			  $(".index_chart").hide(); 
			  $("#index_chart_"+id).show();
	
        }).mouseout(function (){  
			 // $(this).find(".navigation_tab_menu").hide();
             
        });

		})

		$(".price_form_bg").hide();
		$(".price_form_bg").eq(0).show();
		$(".price_tlt_class_bg").find("li").each(function(){
	    $(this).mouseover(function (){  
			  $(this).addClass("price_tlt_class_now")
              $(this).siblings().removeClass("price_tlt_class_now");
			  var id=$(this).attr("id");
			  $(".price_form_bg").hide(); 
			  $("#index_price_"+id).show();
	
        }).mouseout(function (){  
			 // $(this).find(".navigation_tab_menu").hide();
             
        });
		})		

$(".phone_tab_icon").click(function(){
	if($(".phone_tab_list")[0].style.display=="none"){
		$(".phone_tab_list").show();
	}else{
		 $(".phone_tab_list").hide();
	}
})